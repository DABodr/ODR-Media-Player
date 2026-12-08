"""Adding / editing / removing playlist entries and loading the saved playlist.

Mixin of the main window (odr_fileplayer.ODRFilePlayer): methods use the window state."""

import urllib.parse
import os
import re
import threading
import time
from gi.repository import GLib, Gdk, Gtk
from concurrent.futures import ThreadPoolExecutor, as_completed
from .media import (
    list_audio_files,
    load_playlist_entries,
    probe_audio_tags,
    should_ignore_audio_file,
)
from .player import (
    default_stream_title,
    is_pulse_monitor_source,
    is_pulse_source,
    is_stream_url,
    pulse_monitor_title,
    pulse_source_title,
)
from .playlist_model import Track
from .pulseaudio import (
    capture_monitor_source_name,
    list_audio_applications,
    list_audio_inputs,
    route_app_to_capture,
)


class PlaylistSourcesMixin:
    def on_add_files(self, btn):
        if self._playlist_import_running:
            self._msg_info("A playlist import is already in progress.")
            return
        dlg = Gtk.FileChooserDialog(
            title="Add audio files",
            parent=self, action=Gtk.FileChooserAction.OPEN)
        dlg.add_buttons(Gtk.STOCK_CANCEL, Gtk.ResponseType.CANCEL,
                        Gtk.STOCK_OPEN, Gtk.ResponseType.OK)
        dlg.set_select_multiple(True)
        flt = Gtk.FileFilter()
        flt.set_name("Audio files")
        for ext in ["*.mp3","*.wav","*.flac","*.ogg","*.aac","*.m4a","*.opus"]:
            flt.add_pattern(ext)
        dlg.add_filter(flt)
        if dlg.run() == Gtk.ResponseType.OK:
            selected_files = sorted(dlg.get_filenames())
            if selected_files:
                self._start_track_import(
                    selected_files,
                    source_label="File import",
                    loading_hint="Reading file metadata in background.",
                )
        dlg.destroy()

    def on_add_folder(self, btn):
        if self._playlist_import_running:
            self._msg_info("A playlist import is already in progress.")
            return
        dlg = Gtk.FileChooserDialog(
            title="Choose a music folder",
            parent=self, action=Gtk.FileChooserAction.SELECT_FOLDER)
        dlg.add_buttons(Gtk.STOCK_CANCEL, Gtk.ResponseType.CANCEL,
                        Gtk.STOCK_OPEN, Gtk.ResponseType.OK)
        if dlg.run() == Gtk.ResponseType.OK:
            folder = dlg.get_filename()
            if folder:
                self._start_track_import(
                    folder=folder,
                    watch_root=folder,
                    source_label="Folder import",
                    loading_hint="Scanning the selected folder in background.",
                )
        dlg.destroy()

    def on_add_playlist(self, btn):
        dlg = Gtk.FileChooserDialog(
            title="Add playlist file",
            parent=self, action=Gtk.FileChooserAction.OPEN)
        dlg.add_buttons(Gtk.STOCK_CANCEL, Gtk.ResponseType.CANCEL,
                        Gtk.STOCK_OPEN, Gtk.ResponseType.OK)
        dlg.set_select_multiple(True)
        flt = Gtk.FileFilter()
        flt.set_name("Playlist files")
        for ext in ["*.m3u", "*.m3u8", "*.pls"]:
            flt.add_pattern(ext)
            flt.add_pattern(ext.upper())
        dlg.add_filter(flt)
        all_filter = Gtk.FileFilter()
        all_filter.set_name("All files")
        all_filter.add_pattern("*")
        dlg.add_filter(all_filter)

        if dlg.run() == Gtk.ResponseType.OK:
            imported = 0
            skipped = 0
            for playlist_path in dlg.get_filenames():
                try:
                    entries = load_playlist_entries(playlist_path)
                except Exception as exc:
                    self.log(f"Playlist import error ({os.path.basename(playlist_path)}): {exc}")
                    continue

                base_url = ""
                sample_relative = next(
                    (
                        (entry.get("path") or "").strip()
                        for entry in entries
                        if self._looks_like_server_relative_playlist_entry((entry.get("path") or "").strip())
                    ),
                    "",
                )
                if sample_relative:
                    base_url = self._prompt_playlist_base_url(
                        os.path.basename(playlist_path),
                        sample_relative,
                    )
                    if not base_url:
                        self.log(
                            f"Playlist import cancelled ({os.path.basename(playlist_path)}): "
                            "base URL required for server-relative entries."
                        )
                        continue

                for entry in entries:
                    path = (entry.get("path") or "").strip()
                    title_hint = (entry.get("title") or "").strip()
                    if not path:
                        continue
                    if base_url and self._looks_like_server_relative_playlist_entry(path):
                        path = urllib.parse.urljoin(base_url.rstrip("/") + "/", path)
                    if is_stream_url(path):
                        self._add_stream_url(path, title_hint=title_hint)
                        imported += 1
                    elif os.path.isfile(path):
                        if self._add_file(path) is not None:
                            imported += 1
                        else:
                            skipped += 1
                    else:
                        skipped += 1

            self._refresh_pl()
            if imported:
                self.log(f"Playlist import: {imported} entries added.")
            if skipped:
                self.log(f"Playlist import: {skipped} entries skipped (missing or unsupported).")
        dlg.destroy()

    def _looks_like_server_relative_playlist_entry(self, path):
        path = (path or "").strip()
        if not path:
            return False
        if is_stream_url(path):
            return False
        if os.path.isfile(path):
            return False
        if re.match(r"^[A-Za-z]:[\\\\/]", path):
            return False
        return path.startswith("/")

    def _prompt_playlist_base_url(self, playlist_name, sample_path):
        dlg = Gtk.Dialog(
            title="Playlist base URL",
            parent=self,
            modal=True,
        )
        dlg.add_buttons(
            Gtk.STOCK_CANCEL, Gtk.ResponseType.CANCEL,
            Gtk.STOCK_OK, Gtk.ResponseType.OK,
        )
        dlg.set_default_response(Gtk.ResponseType.OK)

        box = dlg.get_content_area()
        box.set_spacing(8)
        box.set_border_width(12)

        title = Gtk.Label(xalign=0)
        title.set_use_markup(True)
        title.set_markup(
            "<b>This playlist contains server-relative entries.</b>"
        )
        box.pack_start(title, False, False, 0)

        hint = Gtk.Label(xalign=0)
        hint.set_use_markup(True)
        hint.set_line_wrap(True)
        hint.set_max_width_chars(54)
        hint.set_markup(
            "Enter the base URL to complete paths like "
            f"<tt>{GLib.markup_escape_text(sample_path)}</tt>\n"
            f"Playlist: <tt>{GLib.markup_escape_text(playlist_name)}</tt>"
        )
        box.pack_start(hint, False, False, 0)

        entry = Gtk.Entry()
        entry.set_placeholder_text("http://host:port")
        entry.set_activates_default(True)
        box.pack_start(entry, False, False, 0)

        dlg.show_all()
        base_url = ""
        if dlg.run() == Gtk.ResponseType.OK:
            candidate = entry.get_text().strip()
            parsed = urllib.parse.urlparse(candidate)
            if parsed.scheme and parsed.netloc:
                base_url = candidate
            else:
                self._msg_warn("Invalid base URL.\nPlease enter a full URL such as http://host:port")
        dlg.destroy()
        return base_url

    def _start_track_import(self, paths=None, folder="", watch_root="", source_label="Track import", loading_hint=""):
        if self._playlist_import_running:
            return
        path_count = len(paths or ())
        if folder:
            self.log(f"{source_label}: started for {folder}")
        elif path_count:
            self.log(f"{source_label}: started for {path_count} selected file(s)")
        self._set_playlist_import_state(True, loading_hint or "Loading tracks in background.")
        worker = threading.Thread(
            target=self._run_track_import_worker,
            args=(tuple(paths or ()), folder or "", watch_root or "", source_label),
            daemon=True,
        )
        worker.start()

    def _run_track_import_worker(self, paths, folder, watch_root, source_label):
        imported_tracks = []
        skipped = 0
        error_message = ""

        try:
            candidate_paths = list_audio_files(folder) if folder else list(paths)
            for path in candidate_paths:
                track = self._probe_track_file(path)
                if track is None:
                    skipped += 1
                    continue
                imported_tracks.append(track)
        except Exception as exc:
            error_message = str(exc)

        GLib.idle_add(
            self._finish_track_import,
            imported_tracks,
            skipped,
            watch_root,
            source_label,
            error_message,
        )

    def _finish_track_import(self, imported_tracks, skipped, watch_root, source_label, error_message):
        try:
            if watch_root:
                self._add_playlist_folder_root(watch_root)
            if imported_tracks:
                for track in imported_tracks:
                    self.playlist.append(track)
                self._refresh_pl()
                self.log(f"{source_label}: {len(imported_tracks)} track(s) added.")

            if skipped:
                self.log(f"{source_label}: {skipped} item(s) skipped.")

            if error_message:
                self.log(f"{source_label} error: {error_message}")
        finally:
            self._set_playlist_import_state(False)
        return False

    def _start_config_playlist_load(self, playlist_paths, playlist_overrides):
        if self._playlist_import_running:
            return
        entry_count = len(playlist_paths or ())
        self.log(f"Saved playlist: loading {entry_count} entry(s) in background.")
        self._set_playlist_import_state(True, "Loading saved playlist in background.")
        worker = threading.Thread(
            target=self._run_config_playlist_load_worker,
            args=(tuple(playlist_paths or ()), dict(playlist_overrides or {})),
            daemon=True,
        )
        worker.start()

    def _run_config_playlist_load_worker(self, playlist_paths, playlist_overrides):
        skipped = 0
        error_message = ""

        try:
            invalid_indices = set()
            resolved = {}
            next_emit_index = 0
            emitted_count = 0
            emit_batch = []
            emit_skipped = 0
            batch_size = 24
            max_workers = min(8, max(2, os.cpu_count() or 4))
            future_map = {}

            with ThreadPoolExecutor(max_workers=max_workers) as executor:
                for index, path in enumerate(playlist_paths):
                    if os.path.isfile(path):
                        future = executor.submit(self._probe_track_file, path)
                        future_map[future] = index
                    elif is_stream_url(path):
                        resolved[index] = self._build_track_for_saved_source(path)
                    else:
                        invalid_indices.add(index)

                for future in as_completed(future_map):
                    index = future_map[future]
                    try:
                        resolved[index] = future.result()
                    except Exception:
                        resolved[index] = None

                    while next_emit_index < len(playlist_paths):
                        if next_emit_index in invalid_indices:
                            emit_skipped += 1
                            skipped += 1
                            next_emit_index += 1
                            continue
                        if next_emit_index not in resolved:
                            break

                        track = resolved.pop(next_emit_index)
                        if track is None:
                            emit_skipped += 1
                            skipped += 1
                        else:
                            override = playlist_overrides.get(str(next_emit_index))
                            if isinstance(override, dict):
                                self._apply_playlist_override(track, override)
                            emit_batch.append(track)
                            emitted_count += 1
                        next_emit_index += 1

                        if len(emit_batch) >= batch_size:
                            GLib.idle_add(
                                self._append_config_playlist_batch,
                                list(emit_batch),
                                emitted_count,
                                len(playlist_paths),
                            )
                            emit_batch.clear()
                        elif emit_skipped >= batch_size:
                            GLib.idle_add(
                                self._append_config_playlist_batch,
                                [],
                                emitted_count,
                                len(playlist_paths),
                            )
                            emit_skipped = 0

            while next_emit_index < len(playlist_paths):
                if next_emit_index in invalid_indices:
                    emit_skipped += 1
                    skipped += 1
                    next_emit_index += 1
                    continue
                if next_emit_index not in resolved:
                    break
                track = resolved.pop(next_emit_index)
                if track is None:
                    emit_skipped += 1
                    skipped += 1
                else:
                    override = playlist_overrides.get(str(next_emit_index))
                    if isinstance(override, dict):
                        self._apply_playlist_override(track, override)
                    emit_batch.append(track)
                    emitted_count += 1
                next_emit_index += 1

            if emit_batch or emit_skipped:
                GLib.idle_add(
                    self._append_config_playlist_batch,
                    list(emit_batch),
                    emitted_count,
                    len(playlist_paths),
                )
        except Exception as exc:
            error_message = str(exc)

        GLib.idle_add(
            self._finish_config_playlist_load,
            emitted_count,
            skipped,
            error_message,
        )

    def _build_track_for_saved_source(self, path):
        title_hint = ""
        duration = "?"
        if is_pulse_monitor_source(path):
            title_hint = pulse_monitor_title(path)
            duration = "LIVE"
        elif is_pulse_source(path):
            title_hint = pulse_source_title(path)
            duration = "LIVE"
        elif is_stream_url(path):
            title_hint = default_stream_title(path)
        return Track(
            path=path,
            artist="",
            title=title_hint,
            album="",
            duration=duration,
            source_label=title_hint,
            source_label_manual=False,
        )

    def _apply_playlist_override(self, track, override):
        if not isinstance(override, dict):
            return

        raw_artist = str(override.get("artist", "") or "")
        raw_title = str(override.get("title", "") or "")
        raw_album = str(override.get("album", "") or "")
        track.source_label = str(override.get("source_label", "") or "")
        track.source_label_manual = bool(override.get("source_label_manual", False))

        manual_metadata = bool(override.get("manual_metadata", False))
        if not manual_metadata and not self._is_live_playlist_track(track):
            manual_metadata = bool(raw_artist or raw_title or raw_album)

        if manual_metadata:
            track.artist = raw_artist
            track.title = raw_title
            track.album = raw_album
        else:
            if self._is_live_playlist_track(track):
                track.artist = ""
                track.title = ""
                track.album = ""
            else:
                track.artist = raw_artist
                track.title = raw_title
                track.album = raw_album

        if track.source_label and not track.title and is_stream_url(track.path):
            track.title = track.source_label

        track.manual_metadata = manual_metadata

    def _default_source_label_for_path(self, path):
        if is_pulse_monitor_source(path):
            return pulse_monitor_title(path)
        if is_pulse_source(path):
            return pulse_source_title(path)
        if is_stream_url(path):
            return default_stream_title(path)
        return ""

    def _append_config_playlist_batch(self, tracks, loaded_count, total_count):
        if tracks:
            for track in tracks:
                self.playlist.append(track)
            # Rebuilding the whole list after every batch of 24 was quadratic (2146 tracks:
            # ~90 rebuilds, about 50 s of busy UI). At most once a second while loading;
            # _finish_config_playlist_load() does the final refresh.
            now = time.monotonic()
            if now - getattr(self, "_import_refresh_at", 0.0) >= 1.0:
                self._import_refresh_at = now
                self._refresh_pl()
        if self._playlist_import_running and hasattr(self, "player_empty_hint"):
            self.player_empty_hint.set_markup(
                f"<i>Loading saved playlist in background. {loaded_count}/{total_count} ready.</i>"
            )
        return False

    def _finish_config_playlist_load(self, loaded_count, skipped, error_message):
        try:
            if self.playlist:
                self._ensure_playable_current()
                self._refresh_pl()
            if loaded_count:
                self.log(f"Saved playlist: {loaded_count} track(s) loaded.")
            if skipped:
                self.log(f"Saved playlist: {skipped} item(s) skipped.")
            if error_message:
                self.log(f"Saved playlist error: {error_message}")
        finally:
            self._set_playlist_import_state(False)
        return False

    def _set_playlist_import_state(self, active, loading_hint=""):
        self._playlist_import_running = bool(active)

        if hasattr(self, "player_actions_bar"):
            self.player_actions_bar.set_sensitive(not active)

        gdk_window = self.get_window()
        if gdk_window is not None:
            if active:
                display = Gdk.Display.get_default()
                cursor = None
                if display is not None:
                    cursor = Gdk.Cursor.new_for_display(display, Gdk.CursorType.WATCH)
                gdk_window.set_cursor(cursor)
            else:
                gdk_window.set_cursor(None)

        if hasattr(self, "player_empty_title"):
            title_markup = "<b>Loading tracks…</b>" if active else "<b>No tracks loaded</b>"
            self.player_empty_title.set_markup(title_markup)
        if hasattr(self, "player_empty_hint"):
            hint_markup = (
                f"<i>{GLib.markup_escape_text(loading_hint or 'Reading audio metadata in background.')}</i>"
                if active else
                "<i>Use Add or Folder to build the playlist.</i>"
            )
            self.player_empty_hint.set_markup(hint_markup)

        self._refresh_player_empty_state()

    def on_add_url(self, btn):
        dlg = Gtk.Dialog(
            title="Add stream URL",
            parent=self,
            modal=True,
        )
        dlg.add_buttons(
            Gtk.STOCK_CANCEL, Gtk.ResponseType.CANCEL,
            Gtk.STOCK_ADD, Gtk.ResponseType.OK,
        )
        box = dlg.get_content_area()
        box.set_spacing(8)
        box.set_border_width(12)

        box.pack_start(Gtk.Label(label="Stream URL:", xalign=0), False, False, 0)
        entry = Gtk.Entry()
        entry.set_placeholder_text("https://example.com/stream")
        entry.set_activates_default(True)
        box.pack_start(entry, False, False, 0)

        hint = Gtk.Label(xalign=0)
        hint.set_use_markup(True)
        hint.set_markup("<i>HTTP(S), ICY and other URI-based GStreamer sources are accepted.</i>")
        box.pack_start(hint, False, False, 0)
        dlg.set_default_response(Gtk.ResponseType.OK)
        dlg.show_all()

        if dlg.run() == Gtk.ResponseType.OK:
            url = entry.get_text().strip()
            if not is_stream_url(url):
                self._msg_warn("Invalid stream URL.\nPlease enter a full URI such as https://example.com/stream")
            else:
                self._add_stream_url(url)
                self._refresh_pl()
                self.log(f"Stream URL added: {url}")
        dlg.destroy()

    def on_add_app_audio(self, btn):
        try:
            apps = list_audio_applications()
        except Exception as exc:
            self._msg_err(f"Unable to query PulseAudio applications.\n\n{exc}")
            return

        if not apps:
            self._msg_info("No running audio application was found in PulseAudio.")
            return

        dlg = Gtk.Dialog(
            title="Capture application audio",
            parent=self,
            modal=True,
        )
        dlg.add_buttons(
            Gtk.STOCK_CANCEL, Gtk.ResponseType.CANCEL,
            Gtk.STOCK_ADD, Gtk.ResponseType.OK,
        )
        dlg.set_default_size(720, 320)
        dlg.set_default_response(Gtk.ResponseType.OK)

        box = dlg.get_content_area()
        box.set_spacing(8)
        box.set_border_width(12)

        hint = Gtk.Label(xalign=0)
        hint.set_use_markup(True)
        hint.set_line_wrap(True)
        hint.set_markup(
            "<i>Select a running audio application to route it into ODR Media Player. "
            "Only one captured app is kept on the dedicated sink at a time.</i>"
        )
        box.pack_start(hint, False, False, 0)

        store = Gtk.ListStore(int, str, str, str)
        for app in apps:
            store.append(
                [
                    int(app["index"]),
                    app["app_name"],
                    app["media_name"] or "—",
                    app["process_id"] or "—",
                ]
            )

        tree = Gtk.TreeView(model=store)
        tree.set_headers_visible(True)
        for column_id, title in enumerate(("App", "Media", "PID"), start=1):
            renderer = Gtk.CellRendererText()
            column = Gtk.TreeViewColumn(title, renderer, text=column_id)
            column.set_resizable(True)
            tree.append_column(column)

        selection = tree.get_selection()
        selection.set_mode(Gtk.SelectionMode.SINGLE)
        if store.get_iter_first() is not None:
            selection.select_iter(store.get_iter_first())

        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scroll.set_shadow_type(Gtk.ShadowType.IN)
        scroll.add(tree)
        box.pack_start(scroll, True, True, 0)

        dlg.show_all()
        if dlg.run() == Gtk.ResponseType.OK:
            model, tree_iter = selection.get_selected()
            if tree_iter is None:
                dlg.destroy()
                self._msg_info("Select one audio application first.")
                return

            sink_input_index = int(model[tree_iter][0])
            app_name = str(model[tree_iter][1])
            media_name = str(model[tree_iter][2])
            try:
                monitor_source = route_app_to_capture(sink_input_index)
            except Exception as exc:
                dlg.destroy()
                self._msg_err(f"Unable to route the application audio.\n\n{exc}")
                return

            self._add_app_audio_track(
                monitor_source,
                f"{app_name} — {media_name}" if media_name and media_name != "—" else app_name,
                source_pid=int(model[tree_iter][3]) if str(model[tree_iter][3]).isdigit() else 0,
                source_app_name=app_name,
            )
            self._refresh_pl()
            self.save_config()
            self.log(f"App audio routed: {app_name} (sink input #{sink_input_index})")
        dlg.destroy()

    def on_add_audio_input(self, btn):
        try:
            inputs = list_audio_inputs()
        except Exception as exc:
            self._msg_err(f"Unable to query PulseAudio inputs.\n\n{exc}")
            return

        if not inputs:
            self._msg_info("No audio input source was found in PulseAudio.")
            return

        dlg = Gtk.Dialog(
            title="Add audio input",
            parent=self,
            modal=True,
        )
        dlg.add_buttons(
            Gtk.STOCK_CANCEL, Gtk.ResponseType.CANCEL,
            Gtk.STOCK_ADD, Gtk.ResponseType.OK,
        )
        dlg.set_default_size(780, 320)
        dlg.set_default_response(Gtk.ResponseType.OK)

        box = dlg.get_content_area()
        box.set_spacing(8)
        box.set_border_width(12)

        hint = Gtk.Label(xalign=0)
        hint.set_use_markup(True)
        hint.set_line_wrap(True)
        hint.set_markup(
            "<i>Select a live audio input source exposed by PulseAudio. "
            "This is typically a microphone, line input, USB interface or external sound card input.</i>"
        )
        box.pack_start(hint, False, False, 0)

        store = Gtk.ListStore(str, str, str, str)
        for item in inputs:
            store.append(
                [
                    item["name"],
                    item["description"],
                    item["sample_specification"] or "—",
                    item["state"] or "—",
                ]
            )

        tree = Gtk.TreeView(model=store)
        tree.set_headers_visible(True)
        for column_id, title in enumerate(("Input", "Description", "Format", "State")):
            renderer = Gtk.CellRendererText()
            column = Gtk.TreeViewColumn(title, renderer, text=column_id)
            column.set_resizable(True)
            tree.append_column(column)

        selection = tree.get_selection()
        selection.set_mode(Gtk.SelectionMode.SINGLE)
        if store.get_iter_first() is not None:
            selection.select_iter(store.get_iter_first())

        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scroll.set_shadow_type(Gtk.ShadowType.IN)
        scroll.add(tree)
        box.pack_start(scroll, True, True, 0)

        dlg.show_all()
        if dlg.run() == Gtk.ResponseType.OK:
            model, tree_iter = selection.get_selected()
            if tree_iter is None:
                dlg.destroy()
                self._msg_info("Select one audio input first.")
                return

            source_name = str(model[tree_iter][0] or "").strip()
            description = str(model[tree_iter][1] or "").strip()
            if not source_name:
                dlg.destroy()
                return

            self._add_audio_input_track(source_name, description)
            self._refresh_pl()
            self.save_config()
            self.log(f"Audio input added: {description or source_name}")
        dlg.destroy()

    def on_edit_entry(self, btn):
        selection = self.tv_pl.get_selection()
        _, paths = selection.get_selected_rows()
        if not paths:
            self._msg_info("Select one playlist entry to edit.")
            return
        if len(paths) != 1 or self._selection_contains_group_row():
            self._msg_warn("Edit works with a single track entry.")
            return
        idx = self._selected_single_track_index()
        if idx is None:
            self._msg_info("Select one playlist entry to edit.")
            return
        if idx < 0 or idx >= len(self.playlist):
            return
        track = self.playlist[idx]
        is_stream = is_stream_url(track.path)
        is_station_stream = is_stream and not is_pulse_monitor_source(track.path) and not is_pulse_source(track.path)
        is_live_source = is_stream
        previous_path = track.path
        previous_source_label = str(getattr(track, "source_label", "") or "").strip()
        previous_source_label_manual = bool(getattr(track, "source_label_manual", False))

        dlg = Gtk.Dialog(
            title="Edit playlist entry",
            parent=self,
            modal=True,
        )
        dlg.add_buttons(
            Gtk.STOCK_CANCEL, Gtk.ResponseType.CANCEL,
            Gtk.STOCK_SAVE, Gtk.ResponseType.OK,
        )
        dlg.set_default_response(Gtk.ResponseType.OK)

        box = dlg.get_content_area()
        box.set_spacing(8)
        box.set_border_width(12)

        grid = Gtk.Grid(row_spacing=8, column_spacing=8)
        box.pack_start(grid, False, False, 0)

        row = 0
        kind_label = Gtk.Label(label="Type:", xalign=1)
        kind_value = Gtk.Label(label="Stream URL" if is_stream else "Local file", xalign=0)
        kind_value.set_selectable(True)
        grid.attach(kind_label, 0, row, 1, 1)
        grid.attach(kind_value, 1, row, 1, 1)

        row += 1
        path_label = Gtk.Label(label="Location:", xalign=1)
        path_entry = Gtk.Entry()
        path_entry.set_text(track.path)
        path_entry.set_editable(is_stream)
        path_entry.set_width_chars(56)
        path_entry.set_hexpand(True)
        path_entry.set_tooltip_text(track.path)
        grid.attach(path_label, 0, row, 1, 1)
        grid.attach(path_entry, 1, row, 1, 1)

        source_name_entry = None
        if is_live_source:
            row += 1
            source_name_entry = Gtk.Entry()
            source_name_entry.set_text(previous_source_label or track.title or self._default_source_label_for_path(track.path))
            source_name_entry.set_hexpand(True)
            grid.attach(
                Gtk.Label(label="Station name:" if is_station_stream else "Source name:", xalign=1),
                0,
                row,
                1,
                1,
            )
            grid.attach(source_name_entry, 1, row, 1, 1)

        if not is_stream:
            row += 1
            hint = Gtk.Label(xalign=0)
            hint.set_use_markup(True)
            hint.set_markup("<i>Local file paths are read-only. Edit the display metadata below.</i>")
            grid.attach(Gtk.Label(label="", xalign=1), 0, row, 1, 1)
            grid.attach(hint, 1, row, 1, 1)

        row += 1
        artist_entry = Gtk.Entry()
        artist_entry.set_text(track.artist)
        artist_entry.set_hexpand(True)
        grid.attach(Gtk.Label(label="Artist:", xalign=1), 0, row, 1, 1)
        grid.attach(artist_entry, 1, row, 1, 1)

        row += 1
        title_entry = Gtk.Entry()
        title_entry.set_text(track.title)
        title_entry.set_hexpand(True)
        grid.attach(Gtk.Label(label="Title:", xalign=1), 0, row, 1, 1)
        grid.attach(title_entry, 1, row, 1, 1)

        row += 1
        album_entry = Gtk.Entry()
        album_entry.set_text(track.album)
        album_entry.set_hexpand(True)
        grid.attach(Gtk.Label(label="Album:", xalign=1), 0, row, 1, 1)
        grid.attach(album_entry, 1, row, 1, 1)

        row += 1
        duration_value = Gtk.Label(label=track.duration or "?", xalign=0)
        duration_value.set_selectable(True)
        grid.attach(Gtk.Label(label="Duration:", xalign=1), 0, row, 1, 1)
        grid.attach(duration_value, 1, row, 1, 1)

        dlg.show_all()
        if dlg.run() == Gtk.ResponseType.OK:
            new_path = path_entry.get_text().strip()
            if is_stream and not is_stream_url(new_path):
                self._msg_warn("Invalid stream URL.\nPlease enter a full URI such as https://example.com/stream")
                dlg.destroy()
                return

            default_source_label = self._default_source_label_for_path(new_path)
            next_source_label = previous_source_label
            next_source_label_manual = previous_source_label_manual
            if source_name_entry is not None:
                entered_source_label = source_name_entry.get_text().strip()
                next_source_label = entered_source_label or default_source_label
                next_source_label_manual = bool(next_source_label and next_source_label != default_source_label)

            next_artist = artist_entry.get_text()
            next_title = title_entry.get_text()
            next_album = album_entry.get_text()
            if source_name_entry is not None and not next_artist and (not next_title or next_title == previous_source_label):
                next_title = next_source_label

            artist_changed = next_artist != track.artist
            title_changed = next_title != track.title
            album_changed = next_album != track.album
            metadata_changed = artist_changed or title_changed or album_changed
            manual_artist_changed = artist_entry.get_text() != track.artist
            manual_title_changed = title_entry.get_text() != track.title
            manual_album_changed = album_entry.get_text() != track.album
            manual_metadata_changed = manual_artist_changed or manual_title_changed or manual_album_changed

            if is_stream:
                track.path = new_path
            if source_name_entry is not None:
                track.source_label = next_source_label
                track.source_label_manual = next_source_label_manual
            track.artist = next_artist
            track.title = next_title
            track.album = next_album
            if manual_metadata_changed:
                track.manual_metadata = True

            self._refresh_pl()
            self._highlight_current(self.playlist.current_idx)

            if idx == self.playlist.current_idx:
                if self.runtime.proc_player is not None and is_stream and previous_path != track.path:
                    self._play_track(idx, start_paused=self.playlist.paused)
                    self.save_config()
                    self.log("Playlist entry updated.")
                    dlg.destroy()
                    return
                self._set_now_playing_label(track if self.runtime.proc_player is not None else None)
                self.write_dls_file(track if self.runtime.proc_player is not None else None)
                self._update_sls_source_preview(track_override=track if self.runtime.proc_player is not None else None)
                self._update_monitor()

            self.save_config()
            self.log("Playlist entry updated.")
        dlg.destroy()

    def on_move_up(self, btn):
        group_keys = self._selected_group_rows_in_order()
        if group_keys:
            if self._move_selected_groups(-1):
                self._refresh_pl()
                self._select_group_rows(group_keys)
            return

        indices = self._selected_indices()
        if not indices or indices[0] <= 0:
            return
        if len(self._selected_group_keys()) != 1:
            self._msg_info("Move works on tracks from a single group.")
            return

        tracks = list(self.playlist.tracks)
        selected_tracks = [tracks[i] for i in indices]
        current_track = self.playlist.current_track()
        selected_set = set(indices)
        for idx in indices:
            if idx - 1 in selected_set:
                continue
            tracks[idx - 1], tracks[idx] = tracks[idx], tracks[idx - 1]
        self.playlist.tracks = tracks
        self._restore_current_track_index(current_track, fallback_idx=max(0, indices[0] - 1))
        self._refresh_pl()
        self._select_tracks(selected_tracks)

    def on_move_down(self, btn):
        group_keys = self._selected_group_rows_in_order()
        if group_keys:
            if self._move_selected_groups(1):
                self._refresh_pl()
                self._select_group_rows(group_keys)
            return

        indices = self._selected_indices()
        if not indices or indices[-1] >= len(self.playlist) - 1:
            return
        if len(self._selected_group_keys()) != 1:
            self._msg_info("Move works on tracks from a single group.")
            return

        tracks = list(self.playlist.tracks)
        selected_tracks = [tracks[i] for i in indices]
        selected_set = set(indices)
        current_track = self.playlist.current_track()
        for idx in reversed(indices):
            if idx + 1 in selected_set:
                continue
            tracks[idx], tracks[idx + 1] = tracks[idx + 1], tracks[idx]
        self.playlist.tracks = tracks
        self._restore_current_track_index(current_track, fallback_idx=min(len(tracks) - 1, indices[-1] + 1))
        self._refresh_pl()
        self._select_tracks(selected_tracks)

    def on_remove(self, btn):
        indices = self._selected_indices()
        if not indices:
            return
        group_count = self._selected_group_row_count()
        track_count = len(indices)

        message = "Remove selected playlist entries?"
        details = f"{track_count} track(s) will be removed."
        if group_count:
            details += f"\nSelection includes {group_count} folder/group row(s)."

        dlg = Gtk.MessageDialog(
            parent=self,
            modal=True,
            message_type=Gtk.MessageType.QUESTION,
            buttons=Gtk.ButtonsType.YES_NO,
            text=message,
        )
        dlg.format_secondary_text(details)
        response = dlg.run()
        dlg.destroy()
        if response != Gtk.ResponseType.YES:
            return

        current_track = self.playlist.current_track()
        removed_current = current_track is not None and any(
            self.playlist.tracks[idx] is current_track for idx in indices
        )

        for idx in reversed(indices):
            del self.playlist.tracks[idx]

        self._restore_current_track_index(current_track, fallback_idx=min(indices[0], len(self.playlist) - 1))
        self._ensure_playable_current()

        if removed_current:
            self._stop_player()
            self._set_now_playing_label()
            self.write_dls_file()
            self._update_sls_source_preview()
            self._update_monitor()

        self._prune_playlist_group_state()
        self._refresh_pl()

    def on_clear(self, btn):
        dlg = Gtk.MessageDialog(parent=self, modal=True,
            message_type=Gtk.MessageType.QUESTION,
            buttons=Gtk.ButtonsType.YES_NO, text="Clear the playlist?")
        if dlg.run() == Gtk.ResponseType.YES:
            self._stop_player()
            self.playlist.clear()
            self.playlist_folder_roots.clear()
            self.playlist_group_enabled.clear()
            self.playlist_group_expanded.clear()
            self._stop_folder_monitors()
            self.store_pl.clear()
            self._set_now_playing_label()
            self.write_dls_file()
            self._update_monitor()
        dlg.destroy()

    def _probe_track_file(self, path):
        if not os.path.isfile(path) or should_ignore_audio_file(path):
            return None
        artist, title, album, dur = probe_audio_tags(path)
        return Track(path=path, artist=artist, title=title, album=album, duration=dur)

    def _add_file(self, path):
        track = self._probe_track_file(path)
        if track is None:
            return None
        self.playlist.append(track)
        return track

    def _add_stream_url(self, url, title_hint=""):
        url = (url or "").strip()
        if not is_stream_url(url):
            return
        title_hint = (title_hint or "").strip()
        default_label = default_stream_title(url)
        source_label = title_hint or default_label
        duration = "?"
        if is_pulse_monitor_source(url):
            title_hint = title_hint or pulse_monitor_title(url)
            duration = "LIVE"
        elif is_pulse_source(url):
            title_hint = title_hint or pulse_source_title(url)
            duration = "LIVE"
        track = Track(
            path=url,
            artist="",
            title=title_hint,
            album="",
            duration=duration,
            source_label=source_label,
            source_label_manual=bool(source_label and source_label != default_label),
        )
        self.playlist.append(track)
        return track

    def _add_app_audio_track(self, monitor_source, title_hint="", source_pid=0, source_app_name=""):
        monitor_source = (monitor_source or capture_monitor_source_name()).strip()
        if not monitor_source:
            return None
        path = f"pulse-monitor://{monitor_source}"
        title_hint = (title_hint or "").strip() or "Desktop audio capture"

        for existing in self.playlist:
            if existing.path == path:
                existing.title = title_hint
                if not getattr(existing, "source_label_manual", False):
                    existing.source_label = title_hint
                existing.source_pid = int(source_pid or 0)
                existing.source_app_name = (source_app_name or "").strip()
                return existing

        track = Track(
            path=path,
            artist="",
            title=title_hint,
            album="",
            duration="LIVE",
            source_label=title_hint,
            source_label_manual=False,
            source_pid=int(source_pid or 0),
            source_app_name=(source_app_name or "").strip(),
        )
        self.playlist.append(track)
        return track

    def _add_audio_input_track(self, source_name, title_hint=""):
        source_name = (source_name or "").strip()
        if not source_name:
            return None
        path = f"pulse-source://{source_name}"
        title_hint = (title_hint or "").strip() or pulse_source_title(path)

        for existing in self.playlist:
            if existing.path == path:
                existing.title = title_hint
                existing.duration = "LIVE"
                if not getattr(existing, "source_label_manual", False):
                    existing.source_label = title_hint
                return existing

        track = Track(
            path=path,
            artist="",
            title=title_hint,
            album="",
            duration="LIVE",
            source_label=title_hint,
            source_label_manual=False,
        )
        self.playlist.append(track)
        return track
