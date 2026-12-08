"""Status timer, process status labels and the DAB+ output monitor.

Mixin of the main window (odr_fileplayer.ODRFilePlayer): methods use the window state."""

import os
import re
import subprocess
import threading
import time
from gi.repository import GLib, Gst
from .constants import DLS_FILE, SLIDE_DUMP, SLIDE_INPUT_FILE
from .encoder import (
    channels_label,
    codec_label,
    is_running,
    output_endpoint_parts,
    output_label,
)
from .media import split_app_audio_title
from .monitor import read_monitor_snapshot
from .player import (
    is_pulse_monitor_source,
    is_pulse_source,
    is_stream_url,
)
from .pulseaudio import current_captured_app_info
from .theme import COLORS as THEME_COLORS


class MonitorMixin:
    # ============================================================
    # TIMER STATUT + MONITEUR
    # ============================================================
    def _on_status_timer(self):
        self._refresh_app_audio_title()
        self._update_player_countdown()
        self._update_player_seek_scale()
        self._update_player_retry_label()
        self._update_silence_warning_state()
        self._update_status()
        self._update_monitor()
        return True

    def _refresh_app_audio_title(self):
        # Runs every second in the GTK thread: the pactl / wmctrl calls (tens of ms each, up to
        # their timeouts when PipeWire hangs) go to a worker thread, one at a time, every 2 s.
        track = self.playlist.current_track()
        if self.runtime.proc_player is None or track is None:
            return
        if not is_pulse_monitor_source(track.path):
            return
        if track.manual_metadata:
            return
        if getattr(self, "_app_audio_title_busy", False):
            return
        now = time.monotonic()
        if (now - self._last_app_audio_title_refresh) < 2.0:
            return
        self._last_app_audio_title_refresh = now
        self._app_audio_title_busy = True
        known_pid = int(getattr(track, "source_pid", 0) or 0)

        def work():
            try:
                app_info = current_captured_app_info()
            except Exception:
                app_info = {}
            pid = known_pid
            if app_info:
                try:
                    pid = int(app_info.get("process_id") or 0)
                except (TypeError, ValueError):
                    pid = 0
            title = self._clean_app_audio_title(self._window_title_for_pid(pid)) if pid > 0 else ""
            GLib.idle_add(self._apply_app_audio_title, track, app_info, pid, title)

        threading.Thread(target=work, daemon=True).start()

    def _apply_app_audio_title(self, track, app_info, pid, title):
        self._app_audio_title_busy = False
        # the source may have changed while the worker ran
        if (
            self.runtime.proc_player is None
            or self.playlist.current_track() is not track
            or track.manual_metadata
        ):
            return False
        if app_info:
            track.source_pid = pid
            track.source_app_name = str(app_info.get("app_name") or track.source_app_name or "").strip()
        if int(getattr(track, "source_pid", 0) or 0) <= 0:
            return False
        if not title and app_info:
            app_name = str(app_info.get("app_name") or "").strip()
            media_name = str(app_info.get("media_name") or "").strip()
            if media_name and media_name not in {"Playback", "Playback Stream", "—"}:
                title = f"{app_name} — {media_name}".strip(" —")
            else:
                title = app_name
        if not title:
            return False

        next_artist = ""
        next_title = title
        split_artist, split_title = split_app_audio_title(title)
        if split_artist and split_title:
            next_artist = split_artist
            next_title = split_title

        if next_artist == track.artist and next_title == track.title:
            return False

        track.artist = next_artist
        track.title = next_title
        self._set_now_playing_label(track)
        self._refresh_playlist_track_row(self.playlist.current_idx)
        self.write_dls_file(track)
        self._update_sls_source_preview(track_override=track)
        self._update_monitor()
        return False

    def _window_title_for_pid(self, pid):
        # The app-audio title refresh runs in the GTK timer loop. Keep the
        # lookup strictly non-blocking and fall back to app/media names instead
        # of traversing the full accessibility tree.
        return self._window_title_from_wmctrl(pid)

    def _window_title_from_wmctrl(self, pid):
        candidate_pids = self._window_candidate_pids(pid)
        if not candidate_pids:
            return ""
        candidate_rank = {candidate_pid: index for index, candidate_pid in enumerate(candidate_pids)}
        try:
            output = subprocess.check_output(
                ["wmctrl", "-lp"],
                text=True,
                errors="replace",
                timeout=1,
            )
        except Exception:
            return ""

        best_rank = None
        best_title = ""
        for line in output.splitlines():
            parts = line.split(None, 4)
            if len(parts) < 5:
                continue
            try:
                window_pid = int(parts[2])
            except (TypeError, ValueError):
                continue
            rank = candidate_rank.get(window_pid)
            if rank is None:
                continue
            title = parts[4].strip()
            if not title:
                continue
            if best_rank is None or rank < best_rank:
                best_rank = rank
                best_title = title
                if rank == 0:
                    break
        return best_title

    def _window_title_from_atspi(self, pid):
        try:
            import pyatspi
        except Exception:
            return ""

        try:
            desktop = pyatspi.Registry.getDesktop(0)
        except Exception:
            return ""

        candidate_pids = self._window_candidate_pids(pid)
        stack = [desktop]
        while stack:
            node = stack.pop()
            try:
                if node.getRoleName() == "frame" and node.get_process_id() in candidate_pids:
                    name = (node.name or "").strip()
                    if name:
                        return name
                for index in range(node.childCount - 1, -1, -1):
                    stack.append(node.getChildAtIndex(index))
            except Exception:
                pass
        return ""

    def _window_candidate_pids(self, pid):
        candidates = []
        seen = set()
        current = int(pid or 0)
        for _ in range(8):
            if current <= 0 or current in seen:
                break
            seen.add(current)
            candidates.append(current)
            try:
                with open(f"/proc/{current}/stat", encoding="utf-8") as handle:
                    stat = handle.read().strip()
                end = stat.rfind(")")
                if end < 0:
                    break
                rest = stat[end + 2 :].split()
                if len(rest) < 2:
                    break
                current = int(rest[1])
            except Exception:
                break
        return tuple(candidates)

    def _clean_app_audio_title(self, title):
        text = (title or "").strip()
        if not text:
            return ""
        text = re.sub(
            r"\s+[—-]\s+(Mozilla Firefox|Firefox|Google Chrome|Chromium|Brave|Microsoft Edge)$",
            "",
            text,
            flags=re.IGNORECASE,
        ).strip()
        text = re.sub(r"\s+", " ", text)
        return text

    def _update_player_countdown(self):
        if not hasattr(self, "lbl_now_countdown"):
            return

        track = self.playlist.current_track()
        if self.runtime.proc_player is None or track is None:
            self._set_player_countdown_label("—")
            return

        remaining_seconds = self._query_remaining_seconds()
        if remaining_seconds is None:
            remaining_seconds = self._parse_track_duration_seconds(track.duration)

        if remaining_seconds is None:
            self._set_player_countdown_label("—")
            return

        self._set_player_countdown_label(self._format_countdown(remaining_seconds))

    def _query_remaining_seconds(self):
        try:
            ok_duration, duration_ns = self.runtime.proc_player.query_duration(Gst.Format.TIME)
            ok_position, position_ns = self.runtime.proc_player.query_position(Gst.Format.TIME)
        except Exception:
            return None

        if not ok_duration or duration_ns <= 0:
            return None

        if not ok_position or position_ns < 0:
            position_ns = 0

        remaining_ns = max(0, duration_ns - position_ns)
        return int(remaining_ns / Gst.SECOND)

    def _query_player_position_ns(self):
        if self.runtime.proc_player is None:
            return None
        try:
            ok_position, position_ns = self.runtime.proc_player.query_position(Gst.Format.TIME)
        except Exception:
            return None
        if not ok_position or position_ns < 0:
            return None
        return position_ns

    def _query_player_duration_ns(self):
        if self.runtime.proc_player is None:
            return None
        try:
            ok_duration, duration_ns = self.runtime.proc_player.query_duration(Gst.Format.TIME)
        except Exception:
            return None
        if not ok_duration or duration_ns <= 0:
            return None
        return duration_ns

    def _player_seek_supported(self, track=None):
        track = track if track is not None else self.playlist.current_track()
        if track is None or self.runtime.proc_player is None:
            return False
        return not (
            is_stream_url(track.path)
            or is_pulse_monitor_source(track.path)
            or is_pulse_source(track.path)
        )

    def _reset_player_seek_scale(self):
        if not hasattr(self, "scale_player_seek"):
            return
        self._player_seek_updating = True
        try:
            self.scale_player_seek.set_sensitive(False)
            self.scale_player_seek.set_range(0, 100)
            self.scale_player_seek.set_value(0)
        finally:
            self._player_seek_updating = False

    def _update_player_seek_scale(self):
        if not hasattr(self, "scale_player_seek"):
            return

        track = self.playlist.current_track()
        if not self._player_seek_supported(track):
            self._reset_player_seek_scale()
            return

        duration_ns = self._query_player_duration_ns()
        if duration_ns is None:
            duration_seconds = self._parse_track_duration_seconds(track.duration)
            if duration_seconds is None:
                self._reset_player_seek_scale()
                return
            duration_seconds = max(1, duration_seconds)
        else:
            duration_seconds = max(1, int(duration_ns / Gst.SECOND))

        position_ns = self._query_player_position_ns()
        position_seconds = 0 if position_ns is None else max(0, int(position_ns / Gst.SECOND))
        position_seconds = min(duration_seconds, position_seconds)

        page_increment = max(5, duration_seconds // 20)
        self._player_seek_updating = True
        try:
            self.scale_player_seek.set_sensitive(True)
            self.scale_player_seek.set_range(0, duration_seconds)
            self.scale_player_seek.set_increments(1, page_increment)
            if not self._player_seek_dragging:
                self.scale_player_seek.set_value(position_seconds)
        finally:
            self._player_seek_updating = False

    def _apply_player_seek_from_scale(self):
        track = self.playlist.current_track()
        if not self._player_seek_supported(track):
            return
        target_seconds = max(0, int(self.scale_player_seek.get_value()))
        try:
            self.runtime.proc_player.seek_simple(
                Gst.Format.TIME,
                Gst.SeekFlags.FLUSH | Gst.SeekFlags.KEY_UNIT,
                target_seconds * Gst.SECOND,
            )
        except Exception:
            return
        self._update_player_countdown()
        self._update_player_seek_scale()

    def on_player_seek_press(self, widget, event):
        if self._player_seek_supported():
            self._player_seek_dragging = True
        return False

    def on_player_seek_release(self, widget, event):
        if self._player_seek_dragging:
            self._player_seek_dragging = False
            self._apply_player_seek_from_scale()
        return False

    def on_player_seek_value_changed(self, widget):
        if self._player_seek_updating or self._player_seek_dragging:
            return
        self._apply_player_seek_from_scale()

    def _restart_player_with_current_position(self):
        if self.runtime.proc_player is None:
            return
        current_idx = self.playlist.current_idx
        if current_idx < 0:
            return
        position_ns = self._query_player_position_ns()
        was_paused = self.playlist.paused
        self._play_track(current_idx, start_position_ns=position_ns, start_paused=was_paused)

    def _parse_track_duration_seconds(self, duration_text):
        value = (duration_text or "").strip()
        if not value or value == "?":
            return None

        parts = value.split(":")
        try:
            if len(parts) == 2:
                minutes, seconds = parts
                return int(minutes) * 60 + int(seconds)
            if len(parts) == 3:
                hours, minutes, seconds = parts
                return int(hours) * 3600 + int(minutes) * 60 + int(seconds)
        except ValueError:
            return None

        return None

    def _format_countdown(self, remaining_seconds):
        total = max(0, int(remaining_seconds))
        hours, rem = divmod(total, 3600)
        minutes, seconds = divmod(rem, 60)
        if hours > 0:
            return f"-{hours}:{minutes:02d}:{seconds:02d}"
        return f"-{minutes}:{seconds:02d}"

    def _set_player_countdown_label(self, text):
        self.lbl_now_countdown.set_text(text)

    def _update_player_retry_label(self):
        track = self.playlist.current_track()
        retry_count = int(self.runtime.player_recovery_count or 0)
        if (
            track is None
            or retry_count <= 0
            or not (
                is_stream_url(track.path)
                or is_pulse_source(track.path)
                or is_pulse_monitor_source(track.path)
            )
        ):
            self.lbl_now_retry.hide()
            self.lbl_now_retry.set_text("")
            return

        self.lbl_now_retry.set_markup(
            f"<span foreground='{THEME_COLORS['red']}'><i>retry connection: {retry_count}</i></span>"
        )
        self.lbl_now_retry.show()

    def _update_status(self):
        audio_ok = is_running(self.runtime.proc_audioenc)
        if audio_ok:
            if self.runtime.silence_warning_active:
                threshold = int(self.spn_silence.get_value())
                warning_text = (
                    "no data detected"
                    if self.runtime.silence_warning_kind == "no-data"
                    else "no audio detected"
                )
                self.lbl_audio_st.set_text(
                    f"● Running, {warning_text}  (>{threshold}s, PID {self.runtime.proc_audioenc.pid})"
                )
                self._set_label_color(self.lbl_audio_st, "orange")
            else:
                self.lbl_audio_st.set_text(f"● Running  (PID {self.runtime.proc_audioenc.pid})")
                self._set_label_color(self.lbl_audio_st, "green")
        elif self.runtime.audio_crash:
            self.lbl_audio_st.set_text("● Error (non-zero exit code)")
            self._set_label_color(self.lbl_audio_st, "orange")
        else:
            self.lbl_audio_st.set_text("● Stopped")
            self._set_label_color(self.lbl_audio_st, "red")

        pad_ok = is_running(self.runtime.proc_padenc)
        if pad_ok:
            if self.runtime.silence_warning_active:
                self.lbl_pad_st.set_text(
                    f"● Running, source inactive  (PID {self.runtime.proc_padenc.pid})"
                )
                self._set_label_color(self.lbl_pad_st, "orange")
            else:
                self.lbl_pad_st.set_text(f"● Running  (PID {self.runtime.proc_padenc.pid})")
                self._set_label_color(self.lbl_pad_st, "green")
        elif self.runtime.pad_crash:
            self.lbl_pad_st.set_text("● Error (non-zero exit code)")
            self._set_label_color(self.lbl_pad_st, "orange")
        else:
            self.lbl_pad_st.set_text("● Stopped")
            self._set_label_color(self.lbl_pad_st, "red")

    def _update_silence_warning_state(self, force_recompute=False):
        threshold = int(self.spn_silence.get_value())
        if threshold <= 0:
            if self.runtime.silence_warning_active:
                self.log("Audio/data warning disabled.")
            self.runtime.reset_silence_state()
            self.runtime.reset_player_recovery()
            return
        if not is_running(self.runtime.proc_audioenc):
            self.runtime.reset_silence_state()
            return

        now = time.monotonic()
        last_data = float(self.runtime.last_audioenc_data_at or 0.0)
        if last_data <= 0.0:
            self.runtime.last_audioenc_data_at = now
            last_data = now

        no_data = (now - last_data) >= threshold
        if no_data:
            if (
                not self.runtime.silence_warning_active
                or self.runtime.silence_warning_kind != "no-data"
            ):
                self.runtime.silence_warning_active = True
                self.runtime.silence_warning_kind = "no-data"
                self.log(
                    f"WARNING: no data detected for more than {threshold} s. "
                    "Encoder kept running."
                )
            self._attempt_player_recovery("no data detected")
            return

        silent = (
            int(self.runtime.monitor_vu_left) <= 0
            and int(self.runtime.monitor_vu_right) <= 0
        )

        if not silent:
            if self.runtime.silence_warning_active:
                self.log("Audio/data returned after warning.")
            self.runtime.reset_silence_state()
            # keep the 30 s retry delay of a source restarted a moment ago: resetting it as soon
            # as audio came back restarted a source failing every few seconds at once, each time
            last_attempt = self.runtime.player_recovery_last_attempt_at
            if last_attempt <= 0.0 or (now - last_attempt) >= 30.0:
                self.runtime.reset_player_recovery()
            self.runtime.last_audioenc_data_at = now
            return

        if self.runtime.silence_started_at <= 0.0:
            self.runtime.silence_started_at = now

        elapsed = int(now - self.runtime.silence_started_at)
        if elapsed >= threshold and (
            not self.runtime.silence_warning_active
            or self.runtime.silence_warning_kind != "no-audio"
        ):
            self.runtime.silence_warning_active = True
            self.runtime.silence_warning_kind = "no-audio"
            self.log(
                f"WARNING: no audio detected for more than {threshold} s. "
                "Encoder kept running."
            )
        if elapsed >= threshold:
            self._attempt_player_recovery("no audio detected")

    def _attempt_player_recovery(self, reason):
        track = self.playlist.current_track()
        if self.runtime.proc_player is None or track is None or self.playlist.paused:
            return

        current_path = track.path or ""
        is_live_source = (
            is_stream_url(current_path)
            or is_pulse_source(current_path)
            or is_pulse_monitor_source(current_path)
        )
        now = time.monotonic()

        if self.runtime.player_recovery_path != current_path:
            self.runtime.reset_player_recovery()
            self.runtime.player_recovery_path = current_path

        if is_live_source:
            retry_interval = 30.0
            if (
                self.runtime.player_recovery_last_attempt_at > 0.0
                and (now - self.runtime.player_recovery_last_attempt_at) < retry_interval
            ):
                return
        elif self.runtime.player_recovery_attempted:
            return

        self.runtime.player_recovery_attempted = True
        self.runtime.player_recovery_path = current_path
        self.runtime.player_recovery_last_attempt_at = now

        if is_live_source:
            self.runtime.player_recovery_count += 1
            self.log(f"Player recovery: restarting current source after {reason}.")
            self._play_track(self.playlist.current_idx, start_paused=False)
            return

        position_ns = self._query_player_position_ns()
        self.log(f"Player recovery: restarting current track after {reason}.")
        self._play_track(
            self.playlist.current_idx,
            start_position_ns=position_ns,
            start_paused=False,
        )

    def _update_monitor(self):
        snapshot = read_monitor_snapshot(
            DLS_FILE,
            self.playlist,
            self.playlist.current_idx,
            self.chk_sls.get_active(),
            SLIDE_DUMP,
            self.runtime.slide_mtime,
            self.runtime.slide_paths,
            self.runtime.slide_wait_seconds,
            self.runtime.slide_rotation_started_at,
            self.runtime.slide_preview_override_path,
            self.runtime.slide_preview_override_until,
        )
        options = self._encoder_options()
        out_addr, out_port = output_endpoint_parts(options.zmq_out)
        playback_active = self.runtime.proc_player is not None
        dl_plus_active = (
            playback_active
            and
            self._effective_dl_plus()
            and snapshot.artist != "—"
            and snapshot.title != "—"
        )

        self.lbl_mon_dls.set_text(snapshot.dls)
        self.lbl_mon_dl_plus.set_text("Active" if dl_plus_active else "Inactive")
        self.lbl_mon_title.set_text(snapshot.title if dl_plus_active else "-")
        self.lbl_mon_artist.set_text(snapshot.artist if dl_plus_active else "-")
        self.lbl_mon_codec.set_text(codec_label(options.codec_index))
        self.lbl_mon_bitrate.set_text(f"{options.bitrate} kbps")
        self.lbl_mon_samplerate.set_text(options.samplerate_text or "—")
        self.lbl_mon_channels.set_text(channels_label(options.channels_index))
        self.lbl_mon_gain.set_text(f"{options.gain} dB")
        mode_text = output_label(options.zmq_out)
        if options.zmq_out2:
            out2_addr, out2_port = output_endpoint_parts(options.zmq_out2)
            mode_text += f" + {output_label(options.zmq_out2)} {out2_addr}:{out2_port}"
        self.lbl_mon_output_mode.set_text(mode_text)
        self.lbl_mon_out_addr.set_text(out_addr or "—")
        self.lbl_mon_out_port.set_text(out_port or "—")

        if not self.chk_sls.get_active():
            self._set_output_slide_image(None, "Slideshows desactivate")
        elif snapshot.slide_path:
            try:
                self._set_output_slide_image(snapshot.slide_path)
                self.runtime.slide_mtime = snapshot.slide_mtime
            except Exception:
                self._set_output_slide_image(None)
        elif os.path.isfile(SLIDE_INPUT_FILE):
            self._set_output_slide_image(SLIDE_INPUT_FILE)
        else:
            self._set_output_slide_image(None)
