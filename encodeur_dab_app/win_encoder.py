"""odr-audioenc / odr-padenc processes, restart, recovery, DLS file.

Mixin of the main window (odr_fileplayer.ODRFilePlayer): methods use the window state."""

import os
import shutil
import subprocess
import time
from gi.repository import GLib, Gtk
from .config_store import atomic_write_text
from .constants import DLS_FILE
from .dls import build_dls_content
from .encoder import (
    EncoderOptions,
    build_audio_cmd,
    build_pad_cmd,
    decode_exit_status,
    is_running,
    parse_audioenc_chunk,
    set_nonblocking,
    use_pad,
)
from .media import (
    cleanup_pad_artifacts,
    import_default_logo,
    normalize_default_logo_paths,
    remove_default_logo,
)


class EncoderMixin:
    # ============================================================
    # ENCODEUR
    # ============================================================
    def on_start(self, btn):
        self._start_all()

    def on_restart_enc(self, btn):
        self._restart_all()

    def on_stop_enc(self, btn):
        self._stop_all()

    def on_save_config(self, btn):
        self.save_config()
        self.log("Configuration saved.")

    def on_show_log(self, btn):
        if self.log_window is None:
            self.log_window = Gtk.Window(title="ODR Media Player log")
            self.log_window.set_transient_for(self)
            self.log_window.set_destroy_with_parent(True)
            self.log_window.set_default_size(900, 420)
            self.log_window.connect("delete-event", self._on_log_window_delete)

            scroll = Gtk.ScrolledWindow()
            scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
            self.log_window.add(scroll)

            self.tv_log = Gtk.TextView(buffer=self.buf_log)
            self.tv_log.set_editable(False)
            self.tv_log.set_cursor_visible(False)
            self.tv_log.set_monospace(True)
            self.tv_log.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
            scroll.add(self.tv_log)

        self.log_window.show_all()
        self.log_window.present()
        self._scroll_log_to_end()

    def on_show_output_versions(self, btn):
        dlg = Gtk.Dialog(
            title="Component versions",
            parent=self,
            modal=True,
        )
        dlg.add_buttons(Gtk.STOCK_CLOSE, Gtk.ResponseType.CLOSE)
        dlg.set_default_size(480, -1)

        box = dlg.get_content_area()
        box.set_spacing(10)
        box.set_border_width(12)

        intro = Gtk.Label(xalign=0)
        intro.set_use_markup(True)
        intro.set_markup("<b>DAB+ output component versions</b>")
        box.pack_start(intro, False, False, 0)

        grid = Gtk.Grid(row_spacing=8, column_spacing=10)
        box.pack_start(grid, False, False, 0)

        rows = [
            ("odr-audioenc:", self._tool_version_label("odr-audioenc")),
            ("odr-padenc:", self._tool_version_label("odr-padenc")),
            ("ImageMagick:", self._imagemagick_version_label()),
        ]
        for row, (label, value) in enumerate(rows):
            key = Gtk.Label(label=label, xalign=1)
            val = Gtk.Label(label=value, xalign=0)
            val.set_selectable(True)
            val.set_ellipsize(3)
            grid.attach(key, 0, row, 1, 1)
            grid.attach(val, 1, row, 1, 1)

        dlg.show_all()
        dlg.run()
        dlg.destroy()

    def _tool_version_label(self, command):
        path = shutil.which(command)
        if not path:
            return "Not found"
        try:
            output = subprocess.check_output(
                [path, "--version"],
                text=True,
                errors="replace",
                timeout=3,
            )
        except Exception:
            return "Version unavailable"

        for line in output.splitlines():
            line = line.strip()
            if line:
                return line
        return "Version unavailable"

    def _imagemagick_version_label(self):
        for command in ("magick", "convert"):
            path = shutil.which(command)
            if not path:
                continue
            try:
                output = subprocess.check_output(
                    [path, "--version"],
                    text=True,
                    errors="replace",
                    timeout=3,
                )
            except Exception:
                continue

            for line in output.splitlines():
                line = line.strip()
                if line:
                    return line
        return "Not found"

    def _on_log_window_delete(self, window, event):
        window.hide()
        return True

    def on_add_default_logo(self, btn):
        dlg = Gtk.FileChooserDialog(
            title="Add default logo",
            parent=self, action=Gtk.FileChooserAction.OPEN)
        dlg.add_buttons(Gtk.STOCK_CANCEL, Gtk.ResponseType.CANCEL,
                        Gtk.STOCK_OPEN, Gtk.ResponseType.OK)
        dlg.set_select_multiple(True)
        initial_dir = self.last_logo_dir if os.path.isdir(self.last_logo_dir) else os.path.expanduser("~")
        if os.path.isdir(initial_dir):
            dlg.set_current_folder(initial_dir)
        image_filter = Gtk.FileFilter()
        image_filter.set_name("Images")
        for pattern in ("*.jpg", "*.jpeg", "*.png", "*.bmp", "*.gif", "*.webp"):
            image_filter.add_pattern(pattern)
            image_filter.add_pattern(pattern.upper())
        dlg.add_filter(image_filter)
        all_files_filter = Gtk.FileFilter()
        all_files_filter.set_name("All files")
        all_files_filter.add_pattern("*")
        dlg.add_filter(all_files_filter)

        selected_paths = dlg.get_filenames() if dlg.run() == Gtk.ResponseType.OK else []
        dlg.destroy()
        if not selected_paths:
            return

        selected_dir = os.path.dirname(selected_paths[0])
        if os.path.isdir(selected_dir):
            self.last_logo_dir = selected_dir

        imported = 0
        errors = []
        for selected in selected_paths:
            try:
                managed_path = import_default_logo(selected)
            except Exception as exc:
                errors.append(f"{os.path.basename(selected)}: {exc}")
                continue

            self.default_logo_paths.append(managed_path)
            imported += 1

        self.default_logo_paths = normalize_default_logo_paths(self.default_logo_paths)
        self._refresh_default_logo_library()
        self._update_sls_source_preview()
        self.save_config()
        if imported == 1:
            self.log("1 default logo imported.")
        elif imported > 1:
            self.log(f"{imported} default logos imported.")

        if errors:
            self._msg_err("Some logos could not be imported.\n\n" + "\n".join(errors[:10]))

    def on_slide_source_changed(self, widget):
        self._update_sls_source_preview()
        # the slide options are odr-padenc arguments (-d / -s): offer the encoder restart
        self._refresh_restart_button()

    def on_output_slide_clicked(self, widget, event):
        if getattr(event, "button", 0) != 1:
            return False
        self._open_preview_image(self.current_output_slide_path, live_output=True)
        return True

    def on_remove_default_logo(self, btn, logo_path):
        self.default_logo_paths = [path for path in self.default_logo_paths if path != logo_path]
        remove_default_logo(logo_path)
        self._refresh_default_logo_library()
        self._update_sls_source_preview()
        self.save_config()
        self.log("Default logo removed.")

    def on_send_dls(self, btn):
        self.write_dls_file()
        self._update_sls_source_preview()
        self.log(f"DLS updated: {self.txt_dls.get_text()}")

    def on_dls_settings_changed(self, widget):
        self._refresh_dls_controls()
        self.write_dls_file()
        self._update_sls_source_preview()
        self._update_monitor()

    def on_encoder_settings_changed(self, widget):
        self._refresh_restart_button()
        self._update_sls_pad_estimate()

    def on_codec_change(self, combo):
        # only when someone changes it: at config load a modal dialog blocked the start-up
        # (and the encoder autostart) until clicked, on an unattended machine too
        if getattr(self, "_applying_config", False):
            if self.cmb_channels.get_active() == 0 and self.cmb_codec.get_active() == 2:
                self.log("WARNING: HE-AAC v2 (SBR + PS) requires stereo: odr-audioenc will refuse "
                         "to start. Choose Stereo or another codec profile.")
            return
        if self.cmb_channels.get_active() == 0 and self.cmb_codec.get_active() == 2:
            self._msg_warn("Invalid combination according to ETSI EN 300 401:\n"
                           "HE-AAC v2 (SBR + PS) requires a stereo signal.\n"
                           "Please choose Stereo or another codec profile.")

    def _start_all(self):
        self._cancel_pending_encoder_recovery()
        if self.runtime.loop_card < 0:
            self._msg_err("ALSA Loopback card not found.\n"
                          "The encoder cannot start without Loopback.\n"
                          "Load the module: sudo modprobe snd-aloop")
            self.btn_start.set_sensitive(True)
            self.btn_stop_enc.set_sensitive(False)
            self.btn_restart_enc.set_sensitive(False)
            return
        if not shutil.which("odr-audioenc"):
            self._msg_err("odr-audioenc was not found in PATH.\n"
                          "Check that ODR mmbTools are installed.")
            self.btn_start.set_sensitive(True)
            self.btn_stop_enc.set_sensitive(False)
            self.btn_restart_enc.set_sensitive(False)
            return

        self.runtime.audio_crash = self.runtime.pad_crash = False
        self.runtime.stopping_audio = self.runtime.stopping_pad = False
        self.runtime.reset_silence_state()
        self.runtime.last_audioenc_data_at = time.monotonic()
        options = self._encoder_options()
        if options.sls_enabled:
            try:
                self._prepare_sls_runtime_asset(allow_placeholder=True)
            except Exception as e:
                self._msg_err(f"Unable to prepare the SLS image.\n\n{e}")
                self.btn_start.set_sensitive(True)
                self.btn_stop_enc.set_sensitive(False)
                self.btn_restart_enc.set_sensitive(False)
                return

        # padenc en premier (crée le socket)
        if use_pad(options) and shutil.which("odr-padenc"):
            self.write_dls_file()
            pad_cmd = build_pad_cmd(options)
            self.log("Starting odr-padenc:")
            self.log(f"  {pad_cmd}")
            self.runtime.proc_padenc = subprocess.Popen(
                f"exec {pad_cmd}", shell=True,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            set_nonblocking(self.runtime.proc_padenc.stdout)
            GLib.io_add_watch(self.runtime.proc_padenc.stdout, GLib.IO_IN | GLib.IO_HUP,
                              self._on_padenc_data)
            GLib.child_watch_add(GLib.PRIORITY_DEFAULT, self.runtime.proc_padenc.pid,
                                 self._on_padenc_exit)
            time.sleep(0.5)
        elif use_pad(options):
            self.log("WARNING: odr-padenc not found — PAD disabled.")

        # audioenc ensuite
        audio_cmd = build_audio_cmd(options)
        self.log("Starting odr-audioenc:")
        self.log(f"  {audio_cmd}")
        self.runtime.proc_audioenc = subprocess.Popen(
            f"exec {audio_cmd}", shell=True,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        set_nonblocking(self.runtime.proc_audioenc.stdout)
        GLib.io_add_watch(self.runtime.proc_audioenc.stdout, GLib.IO_IN | GLib.IO_HUP,
                          self._on_audioenc_data)
        GLib.child_watch_add(GLib.PRIORITY_DEFAULT, self.runtime.proc_audioenc.pid,
                             self._on_audioenc_exit)

        self.runtime.applied_encoder_signature = self._current_encoder_signature()
        self.btn_start.set_sensitive(False)
        self.btn_stop_enc.set_sensitive(True)
        self._refresh_restart_button()
        self.notebook.set_current_page(3)
        self._update_status()

    def _restart_all(self):
        if self.runtime.restart_pending:
            return
        if not self._encoder_running():
            return
        self.runtime.restart_pending = True
        self.log("Encoder restart requested.")
        self._stop_all(restart=True)

    def _stop_all(self, restart=False):
        if not restart:
            self._cancel_pending_encoder_recovery()
        if not restart:
            self.runtime.restart_pending = False

        audio_running = is_running(self.runtime.proc_audioenc)
        pad_running = is_running(self.runtime.proc_padenc)
        if audio_running:
            self.runtime.stopping_audio = True
            self.runtime.proc_audioenc.terminate()
            self.log(f"odr-audioenc stopped (SIGTERM pid={self.runtime.proc_audioenc.pid})")
            self._schedule_force_kill(self.runtime.proc_audioenc, "odr-audioenc")
        if pad_running:
            self.runtime.stopping_pad = True
            self.runtime.proc_padenc.terminate()
            self.log(f"odr-padenc stopped (SIGTERM pid={self.runtime.proc_padenc.pid})")
            self._schedule_force_kill(self.runtime.proc_padenc, "odr-padenc")

        if restart and not audio_running and not pad_running:
            self.runtime.restart_pending = False
            self._restart_after_stop()
            return

        self._set_label_color(self.lbl_audio_st, "red")
        self.lbl_audio_st.set_text("● Stopped")
        self._set_label_color(self.lbl_pad_st, "red")
        self.lbl_pad_st.set_text("● Stopped")
        if restart:
            self.btn_start.set_sensitive(False)
            self.btn_stop_enc.set_sensitive(False)
            self.btn_restart_enc.set_sensitive(False)
        else:
            self.btn_start.set_sensitive(True)
            self.btn_stop_enc.set_sensitive(False)
            self.runtime.applied_encoder_signature = None
            self._refresh_restart_button()

    def _schedule_force_kill(self, proc, name, delay_seconds=4):
        # A process stuck on SIGTERM (blocked ALSA / network output) kept running: the next
        # Start then failed on the busy loopback device or PAD socket.
        def force_kill():
            if is_running(proc):
                try:
                    proc.kill()
                    self.log(f"{name} did not stop after {delay_seconds} s: SIGKILL (pid={proc.pid})")
                except OSError:
                    pass
            return False
        GLib.timeout_add_seconds(delay_seconds, force_kill)

    def _on_audioenc_data(self, source, condition):
        if condition & GLib.IO_HUP:
            return False
        try:
            data = source.read(4096)
            if data:
                self.runtime.last_audioenc_data_at = time.monotonic()
                text = data.decode(errors="replace")
                vu, log_lines = parse_audioenc_chunk(text)
                if vu:
                    self.runtime.monitor_vu_left, self.runtime.monitor_vu_right = vu
                    self._refresh_monitor_vu()
                for line in log_lines:
                    self.log(f"[audioenc] {line}")
        except (BlockingIOError, OSError):
            pass
        return True

    def _on_padenc_data(self, source, condition):
        if condition & GLib.IO_HUP:
            return False
        try:
            data = source.read(4096)
            if data:
                for line in data.decode(errors="replace").splitlines():
                    line = line.strip()
                    if line:
                        self.log(f"[padenc] {line}")
        except (BlockingIOError, OSError):
            pass
        return True

    def _on_audioenc_exit(self, pid, status):
        if self.runtime.stopping_audio:
            self.runtime.audio_crash = False
            self.runtime.stopping_audio = False
        else:
            self.runtime.audio_crash = (status != 0)
        self.runtime.reset_monitor_vu()
        self.runtime.reset_silence_state()
        self._refresh_monitor_vu()
        code = decode_exit_status(status)
        self.log(f"odr-audioenc exited (code={code})")
        if self.runtime.audio_crash and not self.runtime.restart_pending:
            self._schedule_encoder_recovery("odr-audioenc input fault")
        self._update_status()
        if not is_running(self.runtime.proc_padenc):
            cleanup_pad_artifacts()
            if self.runtime.restart_pending:
                self.runtime.restart_pending = False
                GLib.idle_add(self._restart_after_stop)
            else:
                self.btn_start.set_sensitive(True)
                self.btn_stop_enc.set_sensitive(False)
                self.runtime.applied_encoder_signature = None
                self._refresh_restart_button()

    def _on_padenc_exit(self, pid, status):
        unexpected = not self.runtime.stopping_pad and is_running(self.runtime.proc_audioenc)
        if self.runtime.stopping_pad:
            self.runtime.pad_crash = False
            self.runtime.stopping_pad = False
        else:
            self.runtime.pad_crash = (status != 0)
        code = decode_exit_status(status)
        self.log(f"odr-padenc exited (code={code})")
        self._update_status()
        if unexpected and not self.runtime.restart_pending:
            # odr-padenc died alone: audio stayed on air without DLS / slides and nothing
            # restarted it. Restart the whole encoder (odr-padenc must start before odr-audioenc),
            # at most PAD_RESTART_MAX times per PAD_RESTART_WINDOW_S to avoid a restart loop.
            now = time.monotonic()
            recent = [t for t in self._pad_restart_times if now - t < self.PAD_RESTART_WINDOW_S]
            if len(recent) < self.PAD_RESTART_MAX:
                recent.append(now)
                self._pad_restart_times = recent
                self.log("odr-padenc stopped unexpectedly: restarting the encoder.")
                GLib.idle_add(self._restart_all)
            else:
                self._pad_restart_times = recent
                self.log(f"odr-padenc stopped {self.PAD_RESTART_MAX} times in {self.PAD_RESTART_WINDOW_S} s: "
                         "no more automatic restart (audio continues without PAD).")
        if not is_running(self.runtime.proc_audioenc):
            cleanup_pad_artifacts()
            if self.runtime.restart_pending:
                self.runtime.restart_pending = False
                GLib.idle_add(self._restart_after_stop)
            else:
                self.runtime.applied_encoder_signature = None
                self._refresh_restart_button()

    def _restart_after_stop(self):
        self._cancel_pending_encoder_recovery()
        self.log("Restarting encoder...")
        self._start_all()
        return False

    def _schedule_encoder_recovery(self, reason, timeout_seconds=20):
        if self.playlist.paused:
            return
        current_track = self.playlist.current_track()
        if current_track is None:
            return

        if self._encoder_recovery_source_id:
            return

        self._encoder_recovery_deadline = time.monotonic() + max(5, int(timeout_seconds))
        self.log(
            f"Encoder recovery scheduled after {reason}. "
            "Waiting for player source to become active."
        )
        self._encoder_recovery_source_id = GLib.timeout_add_seconds(
            1,
            self._run_encoder_recovery,
        )

    def _run_encoder_recovery(self):
        if self._encoder_running() or self.runtime.restart_pending:
            self._cancel_pending_encoder_recovery()
            return False

        current_track = self.playlist.current_track()
        if current_track is None or self.playlist.paused:
            self._cancel_pending_encoder_recovery()
            return False

        if time.monotonic() >= float(self._encoder_recovery_deadline or 0.0):
            self.log("Encoder recovery aborted: player source did not stabilise in time.")
            self._cancel_pending_encoder_recovery()
            return False

        if self.runtime.proc_player is None:
            return True

        self.log("Encoder recovery: restarting encoder after player transition.")
        self._cancel_pending_encoder_recovery()
        self._start_all()
        return False

    def _encoder_running(self):
        return is_running(self.runtime.proc_audioenc) or is_running(self.runtime.proc_padenc)

    def _current_encoder_signature(self):
        return (
            self.cmb_bitrate.get_active_text() or "128",
            self.cmb_channels.get_active(),
            self.cmb_samplerate.get_active(),
            self.cmb_codec.get_active(),
            self.cmb_pad_len.get_active_text() or "58",
            int(self.spn_gain.get_value()),
            self._get_output_uri(),
            self._get_output2_uri(),
            self.txt_edi_identifier.get_text().strip(),
            int(self.spn_edi_fec.get_value()),
            # odr-padenc command: slideshow on / off (-d) and slide interval (-s)
            build_pad_cmd(self._encoder_options()),
        )

    def _refresh_restart_button(self):
        if not hasattr(self, "btn_restart_enc"):
            return
        enabled = (
            self._encoder_running()
            and not self.runtime.restart_pending
            and self.runtime.applied_encoder_signature is not None
            and self._current_encoder_signature() != self.runtime.applied_encoder_signature
        )
        self.btn_restart_enc.set_sensitive(enabled)

    def _encoder_options(self):
        return EncoderOptions(
            loop_card=self.runtime.loop_card,
            codec_index=self.cmb_codec.get_active(),
            channels_index=self.cmb_channels.get_active(),
            bitrate=self.cmb_bitrate.get_active_text() or "128",
            samplerate_text=self.cmb_samplerate.get_active_text() or "48000 Hz",
            gain=int(self.spn_gain.get_value()),
            silence=int(self.spn_silence.get_value()),
            zmq_out=self._get_output_uri(),
            zmq_out2=self._get_output2_uri(),
            edi_identifier=self.txt_edi_identifier.get_text().strip(),
            edi_fec=int(self.spn_edi_fec.get_value()),
            pad_len=self.cmb_pad_len.get_active_text() or "58",
            default_dls_text=self.txt_dls.get_text(),
            force_default_dls=self.chk_force_default_dls.get_active(),
            dls_from_file=self.chk_dls_from_file.get_active(),
            dl_plus=self.chk_dl_plus.get_active(),
            sls_enabled=self.chk_sls.get_active(),
            sls_title_card=self.chk_sls_title_card.get_active(),
            sls_default_logo=self.chk_sls_default_logo.get_active(),
            slide_dir="\n".join(self.default_logo_paths),
            slide_wait=int(self.spn_slide_wait.get_value()),
        )

    def _default_dls_forced(self):
        return self.chk_force_default_dls.get_active()

    def _effective_dls_from_file(self):
        return self.chk_dls_from_file.get_active() and not self._default_dls_forced()

    def _effective_dl_plus(self):
        return self.chk_dl_plus.get_active() and self._effective_dls_from_file()

    def _refresh_dls_controls(self):
        force_default = self._default_dls_forced()
        self.chk_dls_from_file.set_sensitive(not force_default)
        self.chk_dl_plus.set_sensitive(not force_default and self.chk_dls_from_file.get_active())

    # ============================================================
    # FICHIER DLS
    # ============================================================
    def write_dls_file(self, track_override=None):
        artist = title = ""
        track = track_override if track_override is not None else self.playlist.current_track()
        if (
            self._effective_dls_from_file()
            and (track_override is not None or self.runtime.proc_player is not None)
            and track is not None
        ):
            artist = track.artist
            title = track.title
        try:
            atomic_write_text(
                DLS_FILE,
                build_dls_content(
                    self.txt_dls.get_text(),
                    self._effective_dls_from_file(),
                    self._effective_dl_plus(),
                    artist,
                    title,
                ),
            )
        except Exception as e:
            self.log(f"DLS write error: {e}")
