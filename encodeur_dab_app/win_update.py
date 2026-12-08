"""Update button: check, download, install and restart.

Mixin of the main window (odr_fileplayer.ODRFilePlayer): methods use the window state."""

import os
import threading
from gi.repository import GLib, Gtk
from encodeur_dab_app import updater
from .version import __version__

# set by the update restart: what was running before, started again once (comma list)
RESUME_ENV = "ODR_MEDIA_PLAYER_RESUME"
# odr_fileplayer.py (one folder up): its location tells a .deb installation from a source folder
APP_MAIN_FILE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "odr_fileplayer.py")


class UpdateMixin:
    def _set_update_button(self, text, highlight=False, sensitive=True):
        self.btn_update.set_label(text)
        self.btn_update.set_sensitive(sensitive)
        ctx = self.btn_update.get_style_context()
        if highlight:
            ctx.add_class("suggested-action")
        else:
            ctx.remove_class("suggested-action")

    def _run_in_thread(self, work, done):
        # work() runs in a thread (network / apt), done(result, error) back in the GTK thread
        def target():
            try:
                result, error = work(), None
            except Exception as exc:   # noqa: BLE001 - shown to the user
                result, error = None, exc
            GLib.idle_add(lambda: (done(result, error), False)[1])
        threading.Thread(target=target, daemon=True).start()

    def _background_update_check(self):
        if self._update_busy:
            return False
        self._update_busy = True

        def done(info, error):
            self._update_busy = False
            if error is not None:
                self.log(f"Update check: {error}")
                return
            self._update_info = info
            if updater.is_newer(info["version"]):
                self._set_update_button(f"Update {info['version']}", highlight=True)
                self.log(f"Update available: {info['version']} (installed {__version__}).")
        self._run_in_thread(updater.fetch_latest, done)
        return False

    def on_update(self, btn):
        if self._update_busy:
            return
        self._update_busy = True
        self._set_update_button("Checking…", sensitive=False)

        def done(info, error):
            self._update_busy = False
            self._set_update_button("Update")
            if error is not None:
                self._msg_err(f"Update check failed.\n\n{error}")
                return
            self._update_info = info
            if not updater.is_newer(info["version"]):
                self._msg_info(f"ODR Media Player {__version__} is up to date.")
                return
            self._set_update_button(f"Update {info['version']}", highlight=True)
            self._offer_update(info)
        self._run_in_thread(updater.fetch_latest, done)

    def _offer_update(self, info):
        notes = info["notes"]
        if len(notes) > 1200:
            notes = notes[:1200].rstrip() + "\n…"
        if not updater.is_installed_package(APP_MAIN_FILE):
            self._msg_info(
                f"Version {info['version']} is available (this copy: {__version__}).\n\n"
                "This copy runs from the source folder: update it with git pull, "
                f"or install the .deb from\n{info['page']}\n\n{notes}"
            )
            return
        if not info["deb_url"]:
            self._msg_err(f"Version {info['version']} has no .deb package yet.\n{info['page']}")
            return
        running = []
        if self.runtime.proc_player is not None:
            running.append("playback")
        if self._encoder_running():
            running.append("the encoder")
        text = f"Install ODR Media Player {info['version']}? (installed: {__version__})"
        secondary = notes or "No release notes."
        if running:
            secondary = (
                f"{' and '.join(running).capitalize()} will stop during the installation "
                "(a few seconds, plus the password prompt) and start again afterwards.\n\n"
                + secondary
            )
        dlg = Gtk.MessageDialog(parent=self, modal=True,
            message_type=Gtk.MessageType.QUESTION,
            buttons=Gtk.ButtonsType.OK_CANCEL, text=text)
        dlg.format_secondary_text(secondary)
        response = dlg.run()
        dlg.destroy()
        if response == Gtk.ResponseType.OK:
            self._install_update(info)

    def _install_update(self, info):
        self._update_busy = True
        self._set_update_button("Downloading…", sensitive=False)
        self.log(f"Update: downloading {info['deb_name']}")

        def progress(done_bytes, total):
            if total:
                pct = int(done_bytes * 100 / total)
                GLib.idle_add(lambda: (self.btn_update.set_label(f"Downloading {pct}%"), False)[1])

        def downloaded(path, error):
            if error is not None:
                self._update_busy = False
                self._set_update_button(f"Update {info['version']}", highlight=True)
                self.log(f"Update: {error}")
                self._msg_err(f"Update failed.\n\n{error}")
                return
            self.log("Update: package checked (SHA-256), installing.")
            self._set_update_button("Installing…", sensitive=False)
            # stop only now: the download may take a while, the broadcast keeps going meanwhile
            resume = []
            if self.runtime.proc_player is not None:
                resume.append("player")
            if self._encoder_running():
                resume.append("encoder")
            self.save_config()
            self._stop_everything(bool("encoder" in resume))
            self._run_in_thread(lambda: updater.install(path),
                                lambda _r, err: installed(err, resume))

        def installed(error, resume):
            self._update_busy = False
            if error is not None:
                self.log(f"Update: {error}")
                self._set_update_button(f"Update {info['version']}", highlight=True)
                self._msg_err(f"Installation failed: the current version stays.\n\n{error}")
                self._resume_after_failed_update(resume)
                return
            self.log(f"Update: {info['version']} installed, restarting.")
            os.environ[RESUME_ENV] = ",".join(resume)
            try:
                os.execv(updater.LAUNCHER, [updater.LAUNCHER])
            except OSError as exc:
                os.environ.pop(RESUME_ENV, None)
                self._msg_err(f"{info['version']} is installed, but the restart failed ({exc}).\n"
                              "Close and open ODR Media Player again.")
                self._resume_after_failed_update(resume)

        self._run_in_thread(lambda: updater.download(info, progress=progress), downloaded)

    def _resume_after_failed_update(self, resume):
        self._refresh_folder_monitors()
        self.playlist.manual_skip = False
        if "player" in resume:
            GLib.timeout_add(250, self._autostart_playlist)
        if "encoder" in resume:
            GLib.timeout_add(1500, self._autostart_encoder)
