"""Reading / applying / collecting the application configuration.

Mixin of the main window (odr_fileplayer.ODRFilePlayer): methods use the window state."""

import os
import threading
import time
from gi.repository import GLib, Gdk, GdkPixbuf, Gtk
from encodeur_dab_app import theme
from .app_config import AppConfig
from .config_store import read_config_file, write_flat_config
from .constants import BITRATES, CONF_FILE, PAD_LENGTHS
from .encoder import output_endpoint_parts, output_protocol_index
from .media import (
    build_sls_slide_set,
    estimate_sls_delivery,
    import_default_logo,
    normalize_default_logo_paths,
    resolve_track_artwork,
)
from .player import is_stream_url, now_playing_label
from .playlist_model import Track


class ConfigMixin:
    # ============================================================
    # CONFIG
    # ============================================================
    def save_config(self):
        config = self._collect_app_config()
        settings, playlist, sls_logos = config.to_storage()
        settings["__sls_logos__"] = sls_logos
        write_flat_config(CONF_FILE, settings, playlist)

    def load_config(self):
        if not os.path.isfile(CONF_FILE): return
        settings, playlist_entries, sls_logos = read_config_file(CONF_FILE)
        if not settings and not playlist_entries and not sls_logos:
            return

        config = AppConfig.from_storage(settings, playlist_entries, sls_logos)
        self._apply_app_config(config)

    def _collect_app_config(self):
        return AppConfig(
            bitrate=self.cmb_bitrate.get_active_text() or "128",
            channels=self.cmb_channels.get_active(),
            zmq_out=self._get_output_uri(),
            zmq_out2=self._get_output2_uri(),
            edi_identifier=self.txt_edi_identifier.get_text().strip(),
            edi_fec=int(self.spn_edi_fec.get_value()),
            theme=theme.current_mode(),
            silence=int(self.spn_silence.get_value()),
            sample_rate=self.cmb_samplerate.get_active(),
            codec=self.cmb_codec.get_active(),
            gain=int(self.spn_gain.get_value()),
            volume=self.PLAYER_UNITY_VOLUME,
            dls_text=self.txt_dls.get_text(),
            force_default_dls=self.chk_force_default_dls.get_active(),
            dls_from_file=self.chk_dls_from_file.get_active(),
            dl_plus_on=self.chk_dl_plus.get_active(),
            sls_on=self.chk_sls.get_active(),
            sls_title_card=self.chk_sls_title_card.get_active(),
            sls_cover_local=self.chk_sls_cover_local.get_active(),
            sls_cover_online=self.chk_sls_cover_online.get_active(),
            sls_default_logo=self.chk_sls_default_logo.get_active(),
            slide_dir="",
            sls_logos=list(self.default_logo_paths),
            slide_wait=int(self.spn_slide_wait.get_value()),
            pad_len=self.cmb_pad_len.get_active_text() or "58",
            playlist_autostart=self.chk_playlist_autostart.get_active(),
            encoder_autostart=self.chk_encoder_autostart.get_active(),
            shuffle=self.chk_shuffle.get_active(),
            repeat_mode=self._repeat_mode(),
            local_monitor=self.chk_local_monitor.get_active(),
            watch_loaded_folders=True,
            last_logo_dir=self.last_logo_dir,
            playlist=self.playlist.paths(),
            playlist_folder_roots=list(self.playlist_folder_roots),
            playlist_group_states=dict(self.playlist_group_enabled),
            playlist_overrides=self._collect_playlist_overrides(),
        )

    def _apply_app_config(self, config):
        self._applying_config = True
        try:
            if config.bitrate in BITRATES:
                self.cmb_bitrate.set_active(BITRATES.index(config.bitrate))
            self.cmb_channels.set_active(config.channels)
            _uri = config.zmq_out or "tcp://localhost:9000"
            host, port = output_endpoint_parts(_uri)
            self.cmb_output_proto.set_active(output_protocol_index(_uri))
            self.txt_output_host.set_text(host if host and host != "—" else "localhost")
            try:
                self.spn_output_port.set_value(int(port))
            except (TypeError, ValueError):
                self.spn_output_port.set_value(9000)
            _uri2 = (config.zmq_out2 or "").strip()
            if _uri2:
                host2, port2 = output_endpoint_parts(_uri2)
                self.cmb_output2_proto.set_active(output_protocol_index(_uri2) + 1)
                self.txt_output2_host.set_text(host2 if host2 and host2 != "—" else "")
                try:
                    self.spn_output2_port.set_value(int(port2))
                except (TypeError, ValueError):
                    self.spn_output2_port.set_value(9000)
            else:
                self.cmb_output2_proto.set_active(0)
            self.txt_edi_identifier.set_text(config.edi_identifier or "")
            self._set_theme(config.theme)
            self.spn_edi_fec.set_value(max(0, min(5, config.edi_fec)))
            self.spn_silence.set_value(config.silence)
            self.cmb_samplerate.set_active(config.sample_rate)
            self.cmb_codec.set_active(config.codec)
            self.spn_gain.set_value(config.gain)
            self.txt_dls.set_text(config.dls_text)
            self.chk_force_default_dls.set_active(config.force_default_dls)
            self.chk_dls_from_file.set_active(config.dls_from_file)
            self.chk_dl_plus.set_active(config.dl_plus_on)
            self.chk_sls.set_active(config.sls_on)
            self.chk_sls_title_card.set_active(config.sls_title_card)
            self.chk_sls_cover_local.set_active(config.sls_cover_local)
            self.chk_sls_cover_online.set_active(config.sls_cover_online)
            self.chk_sls_default_logo.set_active(config.sls_default_logo)
            self.default_logo_paths = normalize_default_logo_paths(config.sls_logos)
            if not self.default_logo_paths and config.slide_dir and os.path.isfile(config.slide_dir):
                try:
                    self.default_logo_paths = [import_default_logo(config.slide_dir)]
                    self.log("Legacy SLS logo imported into internal storage.")
                    self.save_config()
                except Exception:
                    self.default_logo_paths = []
            self.spn_slide_wait.set_value(config.slide_wait)
            self._refresh_default_logo_library()
            self._update_sls_source_preview()
            if config.pad_len in PAD_LENGTHS:
                self.cmb_pad_len.set_active(PAD_LENGTHS.index(config.pad_len))
            self.chk_playlist_autostart.set_active(config.playlist_autostart)
            self.chk_encoder_autostart.set_active(config.encoder_autostart)
            self.chk_shuffle.set_active(config.shuffle)
            self._set_repeat_mode(config.repeat_mode)
            self.chk_local_monitor.set_active(config.local_monitor)
            self.last_logo_dir = config.last_logo_dir if os.path.isdir(config.last_logo_dir) else ""
            self.playlist_folder_roots = [
                folder for folder in config.playlist_folder_roots if os.path.isdir(folder)
            ]
            self.playlist_group_enabled = {
                str(key): bool(value) for key, value in config.playlist_group_states.items()
            }
            self.playlist_group_expanded = {}
            self._refresh_dls_controls()

            self.playlist.clear()
            if config.playlist:
                self._start_config_playlist_load(config.playlist, config.playlist_overrides)
            else:
                self._refresh_pl()
        finally:
            self._applying_config = False

    def _collect_playlist_overrides(self):
        overrides = {}
        for index, track in enumerate(self.playlist):
            source_label = str(getattr(track, "source_label", "") or "").strip()
            source_label_manual = bool(getattr(track, "source_label_manual", False))
            default_source_label = self._default_source_label_for_path(track.path)
            source_label_needs_persist = bool(
                source_label
                and is_stream_url(track.path)
                and source_label != default_source_label
            )
            if (
                not getattr(track, "manual_metadata", False)
                and not source_label_manual
                and not source_label_needs_persist
            ):
                continue
            overrides[str(index)] = {
                "artist": track.artist if getattr(track, "manual_metadata", False) else "",
                "title": track.title if getattr(track, "manual_metadata", False) else "",
                "album": track.album if getattr(track, "manual_metadata", False) else "",
                "source_label": source_label,
                "source_label_manual": source_label_manual,
                "manual_metadata": bool(getattr(track, "manual_metadata", False)),
            }
        return overrides

    def _prepare_sls_runtime_asset(self, track_override=None, allow_placeholder=False):
        track = track_override
        if track is None and self.runtime.proc_player is not None:
            track = self.playlist.current_track()

        result = build_sls_slide_set(
            default_logo_paths=self.default_logo_paths,
            include_title_card=self.chk_sls_title_card.get_active(),
            use_local_cover=self.chk_sls_cover_local.get_active(),
            fetch_cover_online=self.chk_sls_cover_online.get_active(),
            online_cache_only=self.chk_sls_cover_online.get_active(),
            include_default_logo=self.chk_sls_default_logo.get_active(),
            track=track,
            default_text=self.txt_dls.get_text().strip() or "Standby",
            allow_placeholder=allow_placeholder,
        )
        self.runtime.slide_paths = list(result.get("paths", ()))
        self.runtime.slide_wait_seconds = int(self.spn_slide_wait.get_value())
        self.runtime.slide_rotation_started_at = time.monotonic()
        self.runtime.slide_mtime = 0
        self.runtime.slide_preview_override_path = result["preview_path"]
        self.runtime.slide_preview_override_until = time.monotonic() + 4.0
        return (
            result["preview_path"],
            result["preview_generated"],
            result.get("preview_source", ""),
            result["count"],
        )

    def _describe_slide_file_markup(self, path, generated=False, slide_source="", slide_count=1):
        fmt, width, height = GdkPixbuf.Pixbuf.get_file_info(path)
        size_bytes = os.path.getsize(path)
        format_name = (
            fmt.get_name().upper()
            if fmt is not None and getattr(fmt, "get_name", None)
            else os.path.splitext(path)[1].lstrip(".").upper() or "UNKNOWN"
        )
        prefix = "Generated title card, " if generated else ""
        if slide_source:
            prefix += f"{slide_source}, "
        rotation = ""
        if slide_count > 1:
            rotation = f", {slide_count} slides, {int(self.spn_slide_wait.get_value())} s rotation"
        return f"<i>{prefix}{width}x{height}, {self._format_file_size(size_bytes)}, {format_name}{rotation}</i>"

    def _refresh_sls_preview_visibility(self):
        title_card_path = getattr(self, "sls_title_card_preview_path", None)
        title_card_visible = (
            hasattr(self, "chk_sls_title_card")
            and self.chk_sls_title_card.get_active()
            and bool(title_card_path)
            and os.path.isfile(title_card_path)
        )
        if hasattr(self, "box_sls_title_card_preview"):
            self.box_sls_title_card_preview.set_visible(title_card_visible)
        if hasattr(self, "chk_sls_cover_local"):
            self.chk_sls_cover_local.set_sensitive(self.chk_sls_title_card.get_active())
        if hasattr(self, "chk_sls_cover_online"):
            self.chk_sls_cover_online.set_sensitive(self.chk_sls_title_card.get_active())
        if hasattr(self, "box_sls_default_logo_preview"):
            self.box_sls_default_logo_preview.set_visible(
                hasattr(self, "chk_sls_default_logo")
                and self.chk_sls_default_logo.get_active()
            )

    def _build_sls_library_card(
        self,
        path,
        *,
        title_text=None,
        title_tooltip=None,
        removable=False,
        remove_path=None,
        info_markup=None,
        tooltip_markup=None,
    ):
        card = Gtk.Frame()
        card.set_shadow_type(Gtk.ShadowType.IN)
        card.set_size_request(178, 156)
        card.set_halign(Gtk.Align.START)
        card.set_valign(Gtk.Align.START)

        row = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        row.set_border_width(6)
        row.set_halign(Gtk.Align.FILL)
        row.set_valign(Gtk.Align.START)
        row.set_hexpand(True)
        card.add(row)

        header = Gtk.Box(spacing=4)
        header.set_size_request(-1, 34)
        title_label = Gtk.Label(label=title_text or self._compact_logo_name(path), xalign=0)
        title_label.set_tooltip_text(title_tooltip or os.path.basename(path))
        header.pack_start(title_label, True, True, 0)

        if removable and remove_path:
            remove_btn = Gtk.Button(label="✕")
            remove_btn.set_relief(Gtk.ReliefStyle.NONE)
            remove_btn.set_size_request(24, 24)
            remove_btn.connect("clicked", self.on_remove_default_logo, remove_path)
            header.pack_end(remove_btn, False, False, 0)
        else:
            spacer = Gtk.Box()
            spacer.set_size_request(24, 24)
            header.pack_end(spacer, False, False, 0)
        row.pack_start(header, False, False, 0)

        thumb = Gtk.Image()
        try:
            preview = GdkPixbuf.Pixbuf.new_from_file_at_scale(path, 88, 66, True)
            thumb.set_from_pixbuf(preview)
        except Exception:
            thumb.set_from_pixbuf(None)
        if tooltip_markup:
            thumb.set_tooltip_markup(tooltip_markup)

        thumb_box = Gtk.Box()
        thumb_box.set_size_request(88, 66)
        thumb_box.set_hexpand(True)
        thumb_box.set_halign(Gtk.Align.CENTER)
        thumb_box.set_valign(Gtk.Align.CENTER)
        thumb.set_halign(Gtk.Align.CENTER)
        thumb.set_valign(Gtk.Align.CENTER)
        thumb.set_hexpand(True)
        thumb.set_vexpand(True)
        thumb_box.pack_start(thumb, True, True, 0)

        click_box = Gtk.EventBox()
        click_box.set_visible_window(False)
        click_box.set_tooltip_text("Click to enlarge")
        click_box.connect("button-press-event", self._on_preview_click, path)
        click_box.add(thumb_box)
        row.pack_start(click_box, False, False, 0)

        info_label = Gtk.Label(xalign=0)
        info_label.set_use_markup(True)
        try:
            info_label.set_markup(info_markup or self._compact_logo_info_markup(path))
        except Exception:
            info_label.set_markup("<i>Preview unavailable.</i>")
        if tooltip_markup:
            info_label.set_tooltip_markup(tooltip_markup)
        row.pack_start(info_label, False, False, 0)
        return card

    def _refresh_title_card_preview(self):
        if not hasattr(self, "box_sls_title_card_slot"):
            return
        for child in list(self.box_sls_title_card_slot.get_children()):
            self.box_sls_title_card_slot.remove(child)

        title_card_path = getattr(self, "sls_title_card_preview_path", None)
        title_card_tooltip = getattr(self, "sls_title_card_preview_tooltip", None)
        title_card_visible = (
            self.chk_sls_title_card.get_active()
            and bool(title_card_path)
            and os.path.isfile(title_card_path)
        )
        if title_card_visible:
            self.box_sls_title_card_slot.pack_start(
                self._build_sls_library_card(
                    title_card_path,
                    title_text="Title card",
                    title_tooltip="Generated title card",
                    info_markup=self._compact_logo_info_markup(title_card_path),
                    tooltip_markup=title_card_tooltip,
                ),
                False,
                False,
                0,
            )
        if hasattr(self, "box_sls_title_card_preview"):
            self.box_sls_title_card_preview.set_visible(title_card_visible)
            self.box_sls_title_card_preview.show_all()
        self._refresh_preview_window_if_matching(title_card_path if title_card_visible else "")

    def _refresh_default_logo_library(self):
        if not hasattr(self, "box_sls_default_logos"):
            return
        for child in list(self.box_sls_default_logos.get_children()):
            self.box_sls_default_logos.remove(child)

        paths = normalize_default_logo_paths(self.default_logo_paths)
        self.default_logo_paths = paths
        include_default_logo = self.chk_sls_default_logo.get_active()
        if hasattr(self, "box_sls_default_logo_preview"):
            self.box_sls_default_logo_preview.set_visible(include_default_logo)

        if not include_default_logo:
            return

        if not paths:
            self.lbl_sls_default_logo_info = Gtk.Label(xalign=0)
            self.lbl_sls_default_logo_info.set_use_markup(True)
            self.lbl_sls_default_logo_info.set_markup("<i>No default logos loaded.</i>")
            self.box_sls_default_logos.pack_start(self.lbl_sls_default_logo_info, False, False, 0)
            self.box_sls_default_logos.show_all()
            return

        for path in paths:
            self.box_sls_default_logos.pack_start(
                self._build_sls_library_card(path, removable=True, remove_path=path),
                False,
                False,
                0,
            )

        self.box_sls_default_logos.show_all()

    def _compact_logo_name(self, path):
        name = os.path.basename(path)
        if len(name) <= 14:
            return name
        root, ext = os.path.splitext(name)
        compact_root = root[:10].rstrip("-_ ")
        return f"{compact_root}…{ext}"

    def _compact_logo_info_markup(self, path):
        fmt, width, height = GdkPixbuf.Pixbuf.get_file_info(path)
        size_bytes = os.path.getsize(path)
        format_name = (
            fmt.get_name().upper()
            if fmt is not None and getattr(fmt, "get_name", None)
            else os.path.splitext(path)[1].lstrip(".").upper() or "UNKNOWN"
        )
        return f"<i>{width}x{height}\n{self._format_file_size(size_bytes)} {format_name}</i>"

    def _update_sls_source_preview(self, track_override=None):
        if not hasattr(self, "box_sls_default_logos"):
            return
        self.sls_title_card_preview_path = None
        self.sls_title_card_preview_tooltip = None
        current_track = track_override
        if current_track is None and self.runtime.proc_player is not None:
            current_track = self.playlist.current_track()

        try:
            preview_path, generated, slide_source, slide_count = self._prepare_sls_runtime_asset(
                track_override=track_override,
                allow_placeholder=True,
            )
            if self.chk_sls_title_card.get_active() and current_track is not None:
                self.sls_title_card_preview_path = preview_path
                self.sls_title_card_preview_tooltip = self._describe_slide_file_markup(
                    preview_path,
                    generated=generated,
                    slide_source=slide_source,
                    slide_count=slide_count,
                )
            self._refresh_title_card_preview()
            self._refresh_default_logo_library()
            self._refresh_sls_preview_visibility()
            self._update_sls_pad_estimate()
            if self.chk_sls.get_active():
                self._set_output_slide_image(preview_path)
            else:
                self._set_output_slide_image(None, "Slideshows desactivate")
            self._schedule_async_cover_fetch(current_track, slide_source)
        except ValueError:
            self.runtime.slide_paths = []
            self.runtime.slide_rotation_started_at = 0.0
            self.runtime.slide_mtime = 0
            self.runtime.slide_preview_override_path = ""
            self.runtime.slide_preview_override_until = 0.0
            self._refresh_title_card_preview()
            self._refresh_default_logo_library()
            self._refresh_sls_preview_visibility()
            self._update_sls_pad_estimate()
            self._set_output_slide_image(None, "Slideshows desactivate" if not self.chk_sls.get_active() else None)
        except Exception:
            self.runtime.slide_paths = []
            self.runtime.slide_rotation_started_at = 0.0
            self.runtime.slide_mtime = 0
            self.runtime.slide_preview_override_path = ""
            self.runtime.slide_preview_override_until = 0.0
            self._refresh_title_card_preview()
            self._refresh_default_logo_library()
            self._refresh_sls_preview_visibility()
            self._update_sls_pad_estimate()
            self._set_output_slide_image(None, "Slideshows desactivate" if not self.chk_sls.get_active() else None)

    def _schedule_async_cover_fetch(self, track, slide_source=""):
        if track is None:
            return
        if not self.chk_sls_title_card.get_active() or not self.chk_sls_cover_online.get_active():
            return
        if slide_source.startswith("embedded cover art") or slide_source.startswith("local cover art"):
            return
        if slide_source.startswith("online cover art"):
            return

        key = self._cover_fetch_key(track)
        if not key or key in self._pending_cover_fetch_keys:
            return

        self._pending_cover_fetch_keys.add(key)
        worker = threading.Thread(
            target=self._async_cover_fetch_worker,
            args=(
                key,
                track.path,
                track.artist,
                track.title,
                track.album,
                self.chk_sls_cover_local.get_active(),
            ),
            daemon=True,
        )
        worker.start()

    def _cover_fetch_key(self, track):
        if track is None:
            return ""
        path = (track.path or "").strip()
        artist = (track.artist or "").strip()
        title = (track.title or "").strip()
        album = (track.album or "").strip()
        if not path or (not artist and not title):
            return ""
        return "\x1f".join((path, artist, title, album))

    def _async_cover_fetch_worker(self, key, path, artist, title, album, use_local_cover):
        artwork_path = ""
        try:
            track = Track(path=path, artist=artist, title=title, album=album, duration="")
            artwork_path, _artwork_source = resolve_track_artwork(
                track,
                use_local=use_local_cover,
                fetch_online=True,
                online_cache_only=False,
            )
        except Exception:
            artwork_path = ""
        GLib.idle_add(self._on_async_cover_fetch_done, key, path, artist, title, album, bool(artwork_path))

    def _on_async_cover_fetch_done(self, key, path, artist, title, album, found_artwork):
        self._pending_cover_fetch_keys.discard(key)
        if not found_artwork:
            return False
        if not self.chk_sls_title_card.get_active() or not self.chk_sls_cover_online.get_active():
            return False

        current = self.playlist.current_track()
        if current is None:
            return False
        if self._cover_fetch_key(current) != key:
            return False
        if current.path != path or current.artist != artist or current.title != title or current.album != album:
            return False

        self._update_sls_source_preview(track_override=current)
        self._update_monitor()
        self.log(f"Cover art cached: {now_playing_label(current)}")
        return False

    def _format_file_size(self, size_bytes):
        size = float(max(0, size_bytes))
        units = ["B", "KB", "MB", "GB"]
        unit_index = 0
        while size >= 1024.0 and unit_index < len(units) - 1:
            size /= 1024.0
            unit_index += 1
        if unit_index == 0:
            return f"{int(size)} {units[unit_index]}"
        return f"{size:.1f} {units[unit_index]}"

    def _update_sls_pad_estimate(self):
        if not hasattr(self, "lbl_sls_pad_estimate"):
            return

        if not self.chk_sls.get_active():
            self.lbl_sls_pad_estimate.set_markup("<i>SLS disabled.</i>")
            return

        try:
            pad_len = int((self.cmb_pad_len.get_active_text() or "58").strip())
        except ValueError:
            pad_len = 58

        rotation_seconds = int(self.spn_slide_wait.get_value())
        estimate = estimate_sls_delivery(self.runtime.slide_paths, pad_len, rotation_seconds)
        if estimate["count"] <= 0:
            self.lbl_sls_pad_estimate.set_markup("<i>No active slideshow image.</i>")
            return

        useful_rate = estimate["useful_bytes_per_sec"] / 1024.0
        max_size = self._format_file_size(estimate["max_size"])
        avg_size = self._format_file_size(estimate["avg_size"])
        seconds_per_slide = max(1, int(round(estimate["seconds_per_slide"])))

        summary = (
            f"<b>PAD/SLS estimate:</b> {estimate['count']} slide(s), avg {avg_size}, max {max_size}, "
            f"PAD {pad_len} ≈ {useful_rate:.1f} KB/s useful, ~{seconds_per_slide} s for the largest slide."
        )
        if rotation_seconds < estimate["seconds_per_slide"]:
            status = (
                f"<span foreground='#c01c28'><b>Warning:</b> {rotation_seconds} s rotation is likely too fast. "
                f"Recommended: at least {estimate['recommended_rotation']} s.</span>"
            )
        else:
            status = (
                f"<span foreground='#2b7a0b'><b>OK:</b> {rotation_seconds} s rotation should fit. "
                f"Recommended minimum with margin: {estimate['recommended_rotation']} s.</span>"
            )
        self.lbl_sls_pad_estimate.set_markup(f"{summary}\n{status}")

    def _set_output_slide_image(self, path, placeholder_text=None):
        if not hasattr(self, "img_slide"):
            return

        placeholder = getattr(self, "lbl_slide_placeholder", None)
        if not path or not os.path.isfile(path):
            self.current_output_slide_path = ""
            self.img_slide.set_from_pixbuf(None)
            self._refresh_preview_window_if_live_output("")
            if placeholder is not None:
                text = placeholder_text or "Slideshows desactivate"
                placeholder.set_markup(f"<i>{GLib.markup_escape_text(text)}</i>")
                placeholder.show()
            return
        try:
            width, height = getattr(self, "output_slide_size", (320, 240))
            pb = GdkPixbuf.Pixbuf.new_from_file_at_scale(path, width, height, True)
            self.current_output_slide_path = path
            self.img_slide.set_from_pixbuf(pb)
            self._refresh_preview_window_if_live_output(path)
            if placeholder is not None:
                placeholder.hide()
        except Exception:
            self.current_output_slide_path = ""
            self.img_slide.set_from_pixbuf(None)
            self._refresh_preview_window_if_live_output("")
            if placeholder is not None:
                text = placeholder_text or "Slideshows desactivate"
                placeholder.set_markup(f"<i>{GLib.markup_escape_text(text)}</i>")
                placeholder.show()

    def _on_preview_click(self, widget, event, path):
        if getattr(event, "button", 0) != 1:
            return False
        self._open_preview_image(path, live_output=False)
        return True

    def _open_preview_image(self, path, live_output=False):
        path = (path or "").strip()
        if not path or not os.path.isfile(path):
            return

        pixbuf = self._load_preview_pixbuf(path)
        if pixbuf is None:
            return

        if self.preview_window is None:
            win = Gtk.Window(type=Gtk.WindowType.TOPLEVEL)
            win.set_transient_for(self)
            win.set_modal(False)
            win.set_decorated(False)
            win.set_resizable(False)
            win.set_skip_taskbar_hint(True)
            win.set_skip_pager_hint(True)
            win.set_keep_above(True)
            win.set_position(Gtk.WindowPosition.CENTER_ON_PARENT)
            win.connect("destroy", self._on_preview_window_destroy)
            win.connect("key-press-event", self._on_preview_window_key)

            click_box = Gtk.EventBox()
            click_box.set_visible_window(False)
            click_box.connect("button-press-event", self._on_preview_window_click)

            self.preview_image = Gtk.Image()
            self.preview_image.set_halign(Gtk.Align.CENTER)
            self.preview_image.set_valign(Gtk.Align.CENTER)
            click_box.add(self.preview_image)
            win.add(click_box)
            self.preview_window = win
            win.show_all()

        self.preview_window_live_output = bool(live_output)
        self.preview_window_path = path
        self._set_preview_window_pixbuf(pixbuf)
        self.preview_window.present()

    def _load_preview_pixbuf(self, path):
        try:
            pixbuf = GdkPixbuf.Pixbuf.new_from_file(path)
        except Exception:
            return None

        workarea = self._get_monitor_workarea()
        max_width = 900
        max_height = 700
        if workarea is not None:
            max_width = max(320, min(1100, int(workarea.width * 0.72)))
            max_height = max(240, min(820, int(workarea.height * 0.78)))

        width = pixbuf.get_width()
        height = pixbuf.get_height()
        if width > max_width or height > max_height:
            scale = min(max_width / float(width), max_height / float(height))
            width = max(1, int(round(width * scale)))
            height = max(1, int(round(height * scale)))
            pixbuf = pixbuf.scale_simple(width, height, GdkPixbuf.InterpType.BILINEAR)
        return pixbuf

    def _set_preview_window_pixbuf(self, pixbuf):
        if self.preview_window is None or self.preview_image is None or pixbuf is None:
            return
        self.preview_image.set_from_pixbuf(pixbuf)
        self.preview_window.resize(
            max(1, pixbuf.get_width()),
            max(1, pixbuf.get_height()),
        )

    def _refresh_preview_window_if_live_output(self, path):
        if self.preview_window is None or not self.preview_window_live_output:
            return
        self._refresh_preview_window(path)

    def _refresh_preview_window_if_matching(self, path):
        if self.preview_window is None or self.preview_window_live_output:
            return
        if self.preview_window_path != (path or "").strip():
            return
        self._refresh_preview_window(path)

    def _refresh_preview_window(self, path):
        path = (path or "").strip()
        if not path or not os.path.isfile(path):
            if self.preview_window is not None:
                self.preview_window.destroy()
            return
        pixbuf = self._load_preview_pixbuf(path)
        if pixbuf is None:
            return
        self.preview_window_path = path
        self._set_preview_window_pixbuf(pixbuf)

    def _on_preview_window_click(self, widget, event):
        if self.preview_window is not None:
            self.preview_window.destroy()
        return True

    def _on_preview_window_key(self, widget, event):
        if event.keyval in (Gdk.KEY_Escape, Gdk.KEY_Return, Gdk.KEY_KP_Enter, Gdk.KEY_space):
            widget.destroy()
            return True
        return False

    def _on_preview_window_destroy(self, widget):
        if widget is self.preview_window:
            self.preview_window = None
            self.preview_image = None
            self.preview_window_path = ""
            self.preview_window_live_output = False
