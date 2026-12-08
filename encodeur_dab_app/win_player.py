"""GStreamer playback towards the ALSA loopback, live-source recovery.

Mixin of the main window (odr_fileplayer.ODRFilePlayer): methods use the window state."""

import time
from gi.repository import GLib, Gst
from .media import detect_loop_card, split_artist_title, try_load_loopback_module
from .monitor import gst_peak_to_vu
from .player import build_pipeline, is_stream_url, now_playing_label


class PlayerMixin:
    # ============================================================
    # LECTEUR (GStreamer natif)
    # ============================================================
    def _on_pl_dblclick(self, tv, path, col):
        it = self.store_pl.get_iter(path)
        if it is None:
            return
        if bool(self.store_pl[it][4]):
            if self.tv_pl.row_expanded(path):
                self.tv_pl.collapse_row(path)
            else:
                self.tv_pl.expand_row(path, False)
            return
        idx = int(self.store_pl[it][0])
        if idx < 0 or idx >= len(self.playlist):
            return
        if not self._is_track_enabled(self.playlist[idx]):
            self._msg_info("Enable this group before playing one of its tracks.")
            return
        self._play_track(idx)

    def on_play_pause(self, btn):
        if self.runtime.loop_card < 0:
            self.log("Attempting to load snd-aloop...")
            try_load_loopback_module()
            self.runtime.loop_card = detect_loop_card()
            if self.runtime.loop_card >= 0:
                self.lbl_src_info.set_text(
                    f"Source: Native ALSA Loopback  (hw:{self.runtime.loop_card},1)")
                self.log(f"Loopback detected: hw:{self.runtime.loop_card} — playback available.")
            else:
                self._msg_warn("ALSA Loopback card not found.\n"
                               "The snd-aloop module must be loaded as root:\n"
                               "  sudo modprobe snd-aloop\n\n"
                               "Playback cannot start without Loopback.")
                return

        if self.runtime.proc_player is None:
            if not self.playlist:
                self._msg_info("The playlist is empty. Add files first.")
                return
            idx = self._ensure_playable_current()
            if idx is None or idx < 0:
                self._msg_info("No enabled track is available. Enable at least one group first.")
                return
            self._play_track(idx)
            return

        if self.playlist.paused:
            self.runtime.proc_player.set_state(Gst.State.PLAYING)
            self.playlist.paused = False
            self.btn_play.set_label("⏸  Pause")
            self.log("Playback resumed.")
        else:
            self.runtime.proc_player.set_state(Gst.State.PAUSED)
            self.playlist.paused = True
            self.btn_play.set_label("▶  Play")
            self.log("Playback paused.")

    def on_stop_play(self, btn):
        self.playlist.manual_skip = True
        self._cancel_pending_player_recovery()
        self._stop_player()
        self.runtime.reset_player_recovery()
        self.playlist.paused = False
        self._highlight_current(-1)
        self._set_now_playing_label()
        self.btn_play.set_label("▶  Play")
        self.write_dls_file()
        self._update_sls_source_preview()
        self._update_monitor()

    def on_next(self, btn):
        self.playlist.manual_skip = True
        self._advance_next()

    def on_prev(self, btn):
        prev_idx = self._previous_playable_index()
        if prev_idx is not None:
            self.playlist.manual_skip = True
            self._play_track(prev_idx)

    def on_local_monitor_toggled(self, button):
        self._restart_player_with_current_position()

    def _stop_player(self):
        self._cancel_pending_player_recovery()
        if self.runtime.player_bus is not None:
            for handler_id in self.runtime.player_bus_handlers:
                try:
                    self.runtime.player_bus.disconnect(handler_id)
                except Exception:
                    pass
            try:
                self.runtime.player_bus.remove_signal_watch()
            except Exception:
                pass
            self.runtime.player_bus = None
            self.runtime.player_bus_handlers = ()
        if self.runtime.proc_player:
            player = self.runtime.proc_player
            player.set_state(Gst.State.NULL)
            try:
                player.get_state(2 * Gst.SECOND)
            except Exception:
                pass
            self.runtime.proc_player = None
        self.runtime.reset_player_vu()
        self.runtime.reset_stream_metadata()
        self._refresh_player_vu()
        self._set_player_countdown_label("—")
        self._reset_player_seek_scale()
        self.playlist.paused = False

    def _play_track(self, idx, start_position_ns=None, start_paused=False):
        if idx < 0 or idx >= len(self.playlist): return
        if not self._is_track_enabled(self.playlist[idx]):
            self._msg_info("Enable this group before playing one of its tracks.")
            return
        self._cancel_pending_player_recovery()
        previous_track = self.playlist.current_track()
        self.playlist.manual_skip = True
        self._stop_player()
        track = self.playlist.set_current(idx)
        if track is None:
            return
        if previous_track is None or previous_track.path != track.path:
            self.runtime.reset_player_recovery()

        info = now_playing_label(track)
        self._set_now_playing_label(track)

        if self.chk_dls_from_file.get_active() or self.chk_force_default_dls.get_active():
            self.write_dls_file(track)
            self._update_monitor()
            if self._effective_dls_from_file():
                self.log(f"DLS updated: {info}")
        self._update_sls_source_preview(track_override=track)

        vol = self.PLAYER_UNITY_VOLUME / 100.0
        card = self.runtime.loop_card

        sr_text = self.cmb_samplerate.get_active_text() or "48000 Hz"
        sample_rate = int(sr_text[:5])
        pipeline_str = build_pipeline(
            track.path,
            vol,
            card,
            sample_rate=sample_rate,
            local_monitor=self.chk_local_monitor.get_active(),
        )
        try:
            self.runtime.proc_player = Gst.parse_launch(pipeline_str)
        except Exception as e:
            self.log(f"GStreamer pipeline error: {e}")
            return

        player = self.runtime.proc_player
        bus = player.get_bus()
        bus.add_signal_watch()
        self.runtime.player_bus = bus
        self.runtime.player_bus_handlers = (
            bus.connect("message::element", self._on_gst_level, player),
            bus.connect("message::tag", self._on_gst_tag, player),
            bus.connect("message::eos", self._on_gst_eos, player),
            bus.connect("message::error", self._on_gst_error, player),
        )

        target_state = Gst.State.PAUSED if start_paused else Gst.State.PLAYING
        self.runtime.proc_player.set_state(target_state)
        self.runtime.player_started_at = time.monotonic()
        if start_position_ns is not None and start_position_ns > 0:
            self.runtime.proc_player.get_state(2 * Gst.SECOND)
            self.runtime.proc_player.seek_simple(
                Gst.Format.TIME,
                Gst.SeekFlags.FLUSH | Gst.SeekFlags.KEY_UNIT,
                start_position_ns,
            )
        self.playlist.paused = start_paused
        self.btn_play.set_label("▶  Play" if start_paused else "⏸  Pause")
        self._highlight_current(idx)
        self._update_player_countdown()
        self._update_player_seek_scale()
        self.playlist.manual_skip = False
        self.log(f"Playback: {info}")

    def _on_gst_level(self, bus, msg, player):
        if player is not self.runtime.proc_player:
            return
        s = msg.get_structure()
        if s and s.get_name() == "level":
            vu = gst_peak_to_vu(s.get_value("peak"))
            if vu:
                self.runtime.player_vu_left, self.runtime.player_vu_right = vu
                self._refresh_player_vu()

    def _on_gst_tag(self, bus, msg, player):
        if player is not self.runtime.proc_player:
            return

        track = self.playlist.current_track()
        if track is None or not is_stream_url(track.path):
            return

        try:
            tags = msg.parse_tag()
        except Exception:
            return

        station_name = self._gst_tag_string(tags, "organization")
        codec_name = self._gst_tag_string(tags, "audio-codec")
        bitrate_value = (
            self._gst_tag_int(tags, "nominal-bitrate")
            or self._gst_tag_int(tags, "bitrate")
        )
        bitrate_label = ""
        if bitrate_value:
            bitrate_label = f"{max(1, int(round(bitrate_value / 1000.0)))} kbps"

        if station_name and station_name != self.runtime.stream_station_name:
            self.runtime.stream_station_name = station_name
            self.log(f"Stream station: {station_name}")

        if codec_name and codec_name != self.runtime.stream_codec:
            self.runtime.stream_codec = codec_name
            self.log(f"Stream codec: {codec_name}")

        if bitrate_label and bitrate_label != self.runtime.stream_bitrate:
            self.runtime.stream_bitrate = bitrate_label
            self.log(f"Stream bitrate: {bitrate_label}")

        title_tag = self._gst_tag_string(tags, "title")
        artist_tag = self._gst_tag_string(tags, "artist")
        album_tag = self._gst_tag_string(tags, "album")
        had_live_metadata = self.runtime.stream_live_metadata_seen
        has_live_metadata = bool(title_tag or artist_tag or album_tag)
        if has_live_metadata:
            self.runtime.stream_live_metadata_seen = True
        metadata_changed = False

        if track.manual_metadata:
            return

        if title_tag:
            split_artist, split_title = split_artist_title(title_tag)
            next_artist = artist_tag or split_artist or ""
            next_title = title_tag
            if split_title and (not artist_tag or split_artist.casefold() == artist_tag.casefold()):
                next_title = split_title

            if track.artist != next_artist:
                track.artist = next_artist
                metadata_changed = True
            if track.title != next_title:
                track.title = next_title
                metadata_changed = True
        elif artist_tag and track.artist != artist_tag:
            track.artist = artist_tag
            metadata_changed = True

        if album_tag and track.album != album_tag:
            track.album = album_tag
            metadata_changed = True

        if not metadata_changed and had_live_metadata == self.runtime.stream_live_metadata_seen:
            return

        info = now_playing_label(track)
        self._set_now_playing_label(track)
        self._refresh_playlist_track_row(self.playlist.current_idx)
        self.write_dls_file(track)
        self._update_sls_source_preview(track_override=track)
        self._update_monitor()
        self.log(f"Stream metadata: {info}")

    def _gst_tag_string(self, tags, key):
        try:
            value = tags.get_value_index(key, 0)
        except Exception:
            return ""
        if value is None:
            return ""
        text = str(value).strip()
        if not text or text in {"-", "—"}:
            return ""
        return text

    def _gst_tag_int(self, tags, key):
        try:
            value = tags.get_value_index(key, 0)
        except Exception:
            return None
        if value is None:
            return None
        try:
            return int(value)
        except (TypeError, ValueError):
            return None

    def _on_gst_eos(self, bus, msg, player):
        if player is not self.runtime.proc_player:
            return
        GLib.idle_add(self._player_finished, player, "end of stream")

    def _on_gst_error(self, bus, msg, player):
        if player is not self.runtime.proc_player:
            return
        err, _ = msg.parse_error()
        self.log(f"[gst] Error: {err.message}")
        GLib.idle_add(self._player_finished, player, err.message or "stream error")

    def _player_finished(self, player, reason="playback ended"):
        if player is not self.runtime.proc_player:
            return False
        if self.playlist.manual_skip:
            return False
        track = self.playlist.current_track()
        if self._is_live_playlist_track(track):
            if is_stream_url(track.path or "") and self.runtime.note_stream_end(
                track.path, reason == "end of stream", time.monotonic()
            ):
                # a .mp3 on a web server, not a radio: it was restarted forever every few seconds
                self.runtime.reset_player_recovery()
                self.log("Player: this web address ends by itself, played as a file. Next track.")
            elif self._schedule_live_player_recovery(reason):
                return False
        self._stop_player()
        self._advance_next()
        return False

    def _run_live_player_recovery(self, expected_idx, expected_path, reason):
        self._player_recovery_source_id = 0
        if self.runtime.proc_player is not None or self.playlist.paused:
            return False
        if expected_idx < 0 or expected_idx >= len(self.playlist):
            return False

        track = self.playlist[expected_idx]
        if track.path != expected_path or not self._is_live_playlist_track(track):
            return False
        if not self._is_track_enabled(track):
            return False

        self.runtime.player_recovery_attempted = True
        self.runtime.player_recovery_path = expected_path
        self.runtime.player_recovery_last_attempt_at = time.monotonic()
        self.runtime.player_recovery_count += 1
        self.log(f"Player recovery: restarting current source after {reason}.")
        self._play_track(expected_idx, start_paused=False)
        return False

    def _schedule_live_player_recovery(self, reason):
        track = self.playlist.current_track()
        if not self._is_live_playlist_track(track):
            return False

        current_idx = self.playlist.current_idx
        current_path = track.path or ""
        if current_idx < 0 or not current_path:
            return False

        if self.runtime.player_recovery_path != current_path:
            self.runtime.reset_player_recovery()
            self.runtime.player_recovery_path = current_path

        retry_interval = 30.0
        now = time.monotonic()
        last_attempt_at = float(self.runtime.player_recovery_last_attempt_at or 0.0)
        delay = 0.0
        if last_attempt_at > 0.0:
            delay = max(0.0, retry_interval - (now - last_attempt_at))

        self._stop_player()

        if delay <= 0.0:
            self._run_live_player_recovery(current_idx, current_path, reason)
            return True

        self._cancel_pending_player_recovery()
        wait_seconds = max(1, int(delay + 0.999))
        self.log(
            f"Player recovery: current source failed ({reason}). "
            f"Retry in {wait_seconds} s."
        )
        self._player_recovery_source_id = GLib.timeout_add(
            int(delay * 1000),
            self._run_live_player_recovery,
            current_idx,
            current_path,
            reason,
        )
        return True

    def _advance_next(self):
        if not self.playlist: return
        nxt = self._next_playable_index(
            self.chk_shuffle.get_active(),
            self._repeat_mode(),
        )
        if nxt is None:
            self.log("End of playlist.")
            self.playlist.stop()
            self._reset_playback_display()
            return
        self._play_track(nxt)
