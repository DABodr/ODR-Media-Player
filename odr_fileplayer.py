#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ODR Media Player — Python 3 + GTK3 + GStreamer
Architecture : GStreamer pipeline → ALSA Loopback → odr-audioenc → ZMQ → odr-dabmux
"""

import gi
gi.require_version('Gdk', '3.0')
gi.require_version('Gtk', '3.0')
gi.require_version('Gst', '1.0')
gi.require_version('GdkPixbuf', '2.0')
from gi.repository import (
    Gdk,
    Gtk,
    GLib,
    Gst,
)
import os
import subprocess
from datetime import datetime
from encodeur_dab_app.constants import DAB_LOGO_FILE
from encodeur_dab_app.app_config import REPEAT_MODE_ALL, REPEAT_MODE_FOLDER, REPEAT_MODE_OFF
from encodeur_dab_app.encoder import is_running, make_output_uri
from encodeur_dab_app.media import detect_loop_card, try_load_loopback_module
from encodeur_dab_app.monitor import draw_vu
from encodeur_dab_app.playlist_model import PlaylistModel
from encodeur_dab_app.runtime_state import RuntimeState
from encodeur_dab_app.ui import set_status_label_markup, show_message
from encodeur_dab_app.view_builders import build_ui
from encodeur_dab_app import theme
from encodeur_dab_app.version import __version__
from encodeur_dab_app.win_playlist_view import PlaylistViewMixin
from encodeur_dab_app.win_playlist_sources import PlaylistSourcesMixin
from encodeur_dab_app.win_folder_watch import FolderWatchMixin
from encodeur_dab_app.win_player import PlayerMixin
from encodeur_dab_app.win_encoder import EncoderMixin
from encodeur_dab_app.win_monitor import MonitorMixin
from encodeur_dab_app.win_update import UpdateMixin
from encodeur_dab_app.win_config import ConfigMixin
from encodeur_dab_app.win_update import RESUME_ENV


class ODRFilePlayer(
    PlaylistViewMixin,
    PlaylistSourcesMixin,
    FolderWatchMixin,
    PlayerMixin,
    EncoderMixin,
    MonitorMixin,
    UpdateMixin,
    ConfigMixin,
    Gtk.Window,
):
    PLAYER_UNITY_VOLUME = 100
    LOG_MAX_LINES = 5000
    LOG_TRIM_TO_LINES = 4000
    PAD_RESTART_MAX = 3
    PAD_RESTART_WINDOW_S = 300
    PLAYLIST_GROUP_PREFIX_FOLDER = "folder:"
    PLAYLIST_GROUP_STREAMS = "__streams__"
    PLAYLIST_GROUP_APP_AUDIO = "__app_audio__"
    PLAYLIST_GROUP_AUDIO_INPUTS = "__audio_inputs__"
    PLAYLIST_GROUP_MISC = "__misc__"
    AUDIO_EXTENSIONS = {".mp3", ".wav", ".flac", ".ogg", ".aac", ".m4a", ".opus"}
    REPEAT_MODE_OPTIONS = (
        (REPEAT_MODE_OFF, "Repeat off"),
        (REPEAT_MODE_ALL, "Repeat all"),
        (REPEAT_MODE_FOLDER, "Repeat folder"),
    )

    def __init__(self):
        super().__init__(title=f"ODR Media Player V{__version__}")
        self._apply_window_icon()
        self._set_initial_window_size()
        self.connect("delete-event", self.on_close)

        # ---- État lecteur ----
        self.playlist = PlaylistModel()

        # ---- État encodeur ----
        self.runtime = RuntimeState()
        self.default_logo_paths = []
        self.last_logo_dir = ""
        self.preview_window = None
        self.preview_image = None
        self.preview_window_path = ""
        self.preview_window_live_output = False
        self.current_output_slide_path = ""
        self._last_app_audio_title_refresh = 0.0
        self._pending_cover_fetch_keys = set()
        self._playlist_import_running = False
        self.repeat_mode = REPEAT_MODE_OFF
        self.playlist_group_enabled = {}
        self.playlist_group_expanded = {}
        self.playlist_folder_roots = []
        self._playlist_model_refreshing = False
        self._playlist_reorder_sync_pending = False
        self._playlist_drag_source_path = None
        self._playlist_drag_start = None
        self._playlist_drag_active = False
        self._applying_config = False
        self._folder_monitors = {}
        self._folder_rescan_sources = {}
        self._folder_scan_in_progress = set()
        self._player_seek_updating = False
        self._player_seek_dragging = False
        self._player_recovery_source_id = 0
        self._encoder_recovery_source_id = 0
        self._pad_restart_times = []
        self._encoder_recovery_deadline = 0.0

        # ---- Init GStreamer ----
        Gst.init(None)

        # ---- Construction UI ----
        self._build_ui()
        self._set_repeat_mode(self.repeat_mode)
        self._refresh_dls_controls()
        self.show_all()
        GLib.idle_add(self._fit_window_to_workarea)

        # ---- Initialisation app ----
        GLib.idle_add(self._init_app)

    def _apply_window_icon(self):
        if not DAB_LOGO_FILE or not os.path.isfile(DAB_LOGO_FILE):
            return
        try:
            Gtk.Window.set_default_icon_from_file(DAB_LOGO_FILE)
        except Exception:
            pass
        try:
            self.set_icon_from_file(DAB_LOGO_FILE)
        except Exception:
            pass

    def _set_initial_window_size(self):
        workarea = self._get_monitor_workarea()
        if workarea is None:
            self.set_default_size(1430, 900)
            return

        width = min(1430, max(980, workarea.width - 60))
        height = min(860, max(680, workarea.height - 50))
        self.set_default_size(width, height)

    def _get_monitor_workarea(self):
        display = Gdk.Display.get_default()
        if display is None:
            return None

        monitor = display.get_primary_monitor()
        if monitor is None:
            screen = Gdk.Screen.get_default()
            if screen is None:
                return None
            rect = Gdk.Rectangle()
            rect.x = 0
            rect.y = 0
            rect.width = screen.get_width()
            rect.height = screen.get_height()
            return rect
        return monitor.get_workarea()

    def _fit_window_to_workarea(self):
        workarea = self._get_monitor_workarea()
        if workarea is None:
            return False

        width, height = self.get_size()
        target_width = min(width, max(980, workarea.width - 40))
        target_height = min(height, max(680, workarea.height - 40))
        self.resize(target_width, target_height)
        self.move(max(workarea.x, 0), max(workarea.y, 0))
        return False

    # ============================================================
    # INITIALISATION
    # ============================================================
    def _init_app(self):
        try_load_loopback_module()
        self.runtime.loop_card = detect_loop_card()

        if self.runtime.loop_card < 0:
            self.lbl_src_info.set_text("Source: Loopback NOT DETECTED  (snd-aloop missing)")
            self.log("WARNING: ALSA Loopback card not found.")
            self.log("  The snd-aloop module is not loaded.")
            self.log("  Load it manually: sudo modprobe snd-aloop")
        else:
            self.lbl_src_info.set_text(
                f"Source: Native ALSA Loopback  (hw:{self.runtime.loop_card},1)")

        self.load_config()
        self.write_dls_file()
        GLib.timeout_add(1000, self._on_status_timer)
        GLib.timeout_add_seconds(1, self._schedule_initial_folder_watch_scan)
        GLib.idle_add(self._run_autostart_actions)
        self._update_info = None
        self._update_busy = False
        # one silent check a little after start-up: the Update button shows when a version is out
        GLib.timeout_add_seconds(20, self._background_update_check)

        if self.runtime.loop_card >= 0:
            self.log(f"ODR Media Player started.  Loopback card: hw:{self.runtime.loop_card}")
        else:
            self.log("ODR Media Player started.  Loopback card: not detected.")
        return False

    def _schedule_initial_folder_watch_scan(self):
        if self._playlist_import_running:
            return True
        for folder in self._watched_folder_paths():
            self._schedule_folder_rescan(folder)
        return False

    def _run_autostart_actions(self):
        resume = set(filter(None, os.environ.pop(RESUME_ENV, "").split(",")))
        if resume:
            self.log(f"Restarted after update: resuming {', '.join(sorted(resume))}.")
        playlist_autostart = "player" in resume or (
            getattr(self, "chk_playlist_autostart", None) is not None
            and self.chk_playlist_autostart.get_active()
        )
        encoder_autostart = "encoder" in resume or (
            getattr(self, "chk_encoder_autostart", None) is not None
            and self.chk_encoder_autostart.get_active()
        )

        if playlist_autostart:
            GLib.timeout_add(250, self._autostart_playlist)

        if encoder_autostart:
            if playlist_autostart:
                GLib.timeout_add(1500, self._autostart_encoder)
            else:
                self._autostart_encoder()
        return False

    def _autostart_encoder(self):
        if self._playlist_import_running:
            return True
        if self._encoder_running():
            return False
        self.log("Autostart enabled for encoder.")
        self._start_all()
        return False

    def _autostart_playlist(self):
        if self._playlist_import_running:
            return True
        if self.runtime.proc_player is not None:
            return False
        if not self.playlist:
            self.log("Autostart playlist enabled, but the playlist is empty.")
            return False
        if self.runtime.loop_card < 0:
            self.log("Autostart playlist skipped: ALSA Loopback not detected.")
            return False

        idx = self._ensure_playable_current()
        if idx is None or idx < 0:
            self.log("Autostart playlist skipped: no enabled track found.")
            return False

        self.log("Autostart enabled for playlist.")
        self._play_track(idx)
        return False

    # ============================================================
    # CONSTRUCTION UI
    # ============================================================
    def _get_output_uri(self):
        return make_output_uri(
            self.cmb_output_proto.get_active(),
            self.txt_output_host.get_text(),
            int(self.spn_output_port.get_value()),
        )

    def _get_output2_uri(self):
        # "" when Output 2 is Off or has no address
        proto = self.cmb_output2_proto.get_active() - 1
        host = self.txt_output2_host.get_text().strip()
        if proto < 0 or not host:
            return ""
        return make_output_uri(proto, host, int(self.spn_output2_port.get_value()))

    def _build_ui(self):
        build_ui(self)
        self.notebook.connect("switch-page", self.on_notebook_switch_page)
        self._bind_encoder_settings_watchers()

    def _bind_encoder_settings_watchers(self):
        watched = [
            (self.cmb_bitrate, "changed"),
            (self.cmb_channels, "changed"),
            (self.cmb_samplerate, "changed"),
            (self.cmb_codec, "changed"),
            (self.cmb_pad_len, "changed"),
            (self.spn_gain, "value-changed"),
            (self.cmb_output_proto, "changed"),
            (self.txt_output_host, "changed"),
            (self.spn_output_port, "value-changed"),
            (self.cmb_output2_proto, "changed"),
            (self.txt_output2_host, "changed"),
            (self.spn_output2_port, "value-changed"),
            (self.txt_edi_identifier, "changed"),
            (self.spn_edi_fec, "value-changed"),
        ]
        for widget, signal in watched:
            widget.connect(signal, self.on_encoder_settings_changed)
        self.spn_silence.connect("value-changed", self._on_silence_warning_changed)

    def _on_silence_warning_changed(self, widget):
        self._update_silence_warning_state(force_recompute=True)
        self._update_status()

    def on_notebook_switch_page(self, notebook, page, page_num):
        GLib.idle_add(self._clear_default_dls_selection)

    def on_default_dls_focus_in(self, widget, event):
        GLib.idle_add(self._clear_default_dls_selection)
        return False

    def _clear_default_dls_selection(self):
        if not hasattr(self, "txt_dls"):
            return False
        try:
            cursor_pos = self.txt_dls.get_position()
        except Exception:
            cursor_pos = 0
        if cursor_pos is None or cursor_pos < 0:
            cursor_pos = len(self.txt_dls.get_text() or "")
        try:
            self.txt_dls.select_region(cursor_pos, cursor_pos)
        except Exception:
            pass
        return False

    # ============================================================
    # VU MÈTRE — dessin Cairo direct
    # ============================================================
    def _draw_player_vu(self, widget, cr):
        w = widget.get_allocated_width()
        h = widget.get_allocated_height()
        draw_vu(cr, w, h, self.runtime.player_vu_left, self.runtime.player_vu_right)

    def _draw_monitor_vu(self, widget, cr):
        w = widget.get_allocated_width()
        h = widget.get_allocated_height()
        draw_vu(cr, w, h, self.runtime.monitor_vu_left, self.runtime.monitor_vu_right)

    def _refresh_player_vu(self):
        if hasattr(self, "dwa_player_vu"):
            self.dwa_player_vu.queue_draw()

    def _refresh_monitor_vu(self):
        self.dwa_vu.queue_draw()

    # ============================================================
    # LOG
    # ============================================================
    def log(self, msg):
        ts = datetime.now().strftime("%H:%M:%S")
        end = self.buf_log.get_end_iter()
        self.buf_log.insert(end, f"{ts}  {msg}\n")
        self._trim_log_buffer()
        self._scroll_log_to_end()

    def _trim_log_buffer(self):
        line_count = self.buf_log.get_line_count()
        if line_count <= self.LOG_MAX_LINES:
            return

        trim_lines = max(1, line_count - self.LOG_TRIM_TO_LINES)
        start = self.buf_log.get_start_iter()
        end = self.buf_log.get_iter_at_line(trim_lines)
        self.buf_log.delete(start, end)

    def _scroll_log_to_end(self):
        if self.tv_log is None:
            return
        end = self.buf_log.get_end_iter()
        self.tv_log.scroll_to_iter(end, 0, False, 0, 0)

    # ============================================================
    # FERMETURE
    # ============================================================
    def on_close(self, win, event):
        player_alive = self.runtime.proc_player is not None
        audio_alive = is_running(self.runtime.proc_audioenc)
        pad_alive = is_running(self.runtime.proc_padenc)
        # nothing running: quit without asking (response was unset, the handler raised and the
        # window was destroyed while the process kept running, invisible)
        response = Gtk.ResponseType.YES
        if player_alive or audio_alive or pad_alive:
            dlg = Gtk.MessageDialog(parent=self, modal=True,
                message_type=Gtk.MessageType.QUESTION,
                buttons=Gtk.ButtonsType.YES_NO,
                text="Quit ODR Media Player?")
            dlg.format_secondary_text(
                "Closing the application will stop playback and all encoder processes."
            )
            response = dlg.run()
            dlg.destroy()
        if response != Gtk.ResponseType.YES:
            return True

        self.save_config()
        self._stop_everything(audio_alive or pad_alive)
        Gtk.main_quit()
        return True

    def _stop_everything(self, encoder_alive):
        self._stop_folder_monitors()
        self.playlist.manual_skip = True
        self._cancel_pending_encoder_recovery()
        self._stop_player()
        if encoder_alive:
            self._stop_all()
            # the SIGKILL fallback timer never fires once the main loop has quit: wait here
            for proc in (self.runtime.proc_audioenc, self.runtime.proc_padenc):
                if not is_running(proc):
                    continue
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.kill()
                except OSError:
                    pass

    # ============================================================
    # MISE À JOUR
    # ============================================================
    def _set_theme(self, mode):
        mode = theme.apply_theme(mode)
        self.btn_theme.set_label(theme.toggle_label(mode))
        self.btn_theme.set_tooltip_text(theme.toggle_tooltip(mode))
        # colours set by code (playlist rows, status labels, now-playing markup) follow the palette
        if hasattr(self, "tv_pl"):
            self.tv_pl.queue_draw()
        if hasattr(self, "lbl_audio_st"):
            self._update_status()
        if hasattr(self, "lbl_now"):
            self._set_now_playing_label(self.playlist.current_track() if self.runtime.proc_player else None)

    def on_toggle_theme(self, btn):
        self._set_theme("light" if theme.current_mode() == "dark" else "dark")
        self.save_config()

    # ============================================================
    # UTILITAIRES
    # ============================================================
    def _set_label_color(self, lbl, color):
        set_status_label_markup(lbl, color)

    def _msg_info(self, text):
        show_message(self, Gtk.MessageType.INFO, text)

    def _msg_warn(self, text):
        show_message(self, Gtk.MessageType.WARNING, text)

    def _msg_err(self, text):
        show_message(self, Gtk.MessageType.ERROR, text)


# ============================================================
# POINT D'ENTRÉE
# ============================================================
if __name__ == "__main__":
    import locale
    import sys
    from encodeur_dab_app.instance import acquire_instance_lock, lock_holder_pid
    locale.setlocale(locale.LC_NUMERIC, "C")
    _instance_lock = acquire_instance_lock()
    if _instance_lock is None:
        # a second instance would overwrite the DLS / slides / PAD sockets of the one on air
        pid = lock_holder_pid()
        dialog = Gtk.MessageDialog(
            message_type=Gtk.MessageType.WARNING,
            buttons=Gtk.ButtonsType.OK,
            text="ODR Media Player is already running.",
        )
        dialog.format_secondary_text(
            (f"It runs as process {pid}. " if pid else "")
            + "A second instance would replace the DLS, the slides and the PAD link "
            "of the one on air: use the open window."
        )
        dialog.set_title("ODR Media Player")
        dialog.run()
        dialog.destroy()
        sys.exit(1)
    app = ODRFilePlayer()
    Gtk.main()
