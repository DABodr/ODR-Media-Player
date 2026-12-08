"""Watched music folders: new files added to the playlist.

Mixin of the main window (odr_fileplayer.ODRFilePlayer): methods use the window state."""

import os
import threading
from gi.repository import GLib, Gio
from .media import list_audio_files


class FolderWatchMixin:
    def _refresh_folder_monitors(self):
        target_folders = set(self._watched_folder_paths())

        for folder, source_id in list(self._folder_rescan_sources.items()):
            if folder in target_folders:
                continue
            try:
                GLib.source_remove(source_id)
            except Exception:
                pass
            self._folder_rescan_sources.pop(folder, None)

        for folder, monitor in list(self._folder_monitors.items()):
            if folder in target_folders:
                continue
            try:
                monitor.cancel()
            except Exception:
                pass
            self._folder_monitors.pop(folder, None)
            self._folder_scan_in_progress.discard(folder)

        for folder in sorted(target_folders):
            created = self._ensure_folder_monitor(folder)
            if created:
                self._schedule_folder_rescan(folder)

    def _on_folder_monitor_changed(self, monitor, file_obj, other_file_obj, event_type, folder):
        relevant_events = {
            Gio.FileMonitorEvent.CREATED,
            Gio.FileMonitorEvent.MOVED_IN,
            Gio.FileMonitorEvent.RENAMED,
            Gio.FileMonitorEvent.CHANGES_DONE_HINT,
        }
        if event_type not in relevant_events:
            return

        candidate_paths = []
        for item in (file_obj, other_file_obj):
            if item is None:
                continue
            try:
                path = item.get_path()
            except Exception:
                path = None
            if path:
                candidate_paths.append(path)

        has_directory = any(os.path.isdir(path) for path in candidate_paths)
        if has_directory:
            for path in candidate_paths:
                if os.path.isdir(path):
                    self._ensure_folder_monitor(path)

        if candidate_paths and not has_directory and not any(self._is_relevant_audio_path(path) for path in candidate_paths):
            return
        self._schedule_folder_rescan(folder)

    def _schedule_folder_rescan(self, folder):
        existing = self._folder_rescan_sources.pop(folder, None)
        if existing:
            try:
                GLib.source_remove(existing)
            except Exception:
                pass
        self._folder_rescan_sources[folder] = GLib.timeout_add_seconds(2, self._run_folder_rescan, folder)

    def _run_folder_rescan(self, folder):
        self._folder_rescan_sources.pop(folder, None)
        if folder in self._folder_scan_in_progress:
            return False
        if not os.path.isdir(folder):
            self._refresh_folder_monitors()
            return False
        self._folder_scan_in_progress.add(folder)
        worker = threading.Thread(
            target=self._scan_folder_for_new_tracks_worker,
            args=(folder,),
            daemon=True,
        )
        worker.start()
        return False

    def _scan_folder_for_new_tracks_worker(self, folder):
        new_tracks = []
        error_message = ""
        try:
            existing_paths = {
                track.path
                for track in self.playlist
                if self._is_local_audio_track(track) and os.path.dirname(track.path or "").strip() == folder
            }
            for path in list_audio_files(folder):
                if path in existing_paths:
                    continue
                track = self._probe_track_file(path)
                if track is not None:
                    new_tracks.append(track)
        except Exception as exc:
            error_message = str(exc)
        GLib.idle_add(self._finish_folder_watch_scan, folder, new_tracks, error_message)

    def _finish_folder_watch_scan(self, folder, new_tracks, error_message):
        self._folder_scan_in_progress.discard(folder)

        added = 0
        existing_paths = {track.path for track in self.playlist}
        for track in new_tracks:
            if track.path in existing_paths:
                continue
            self.playlist.append(track)
            existing_paths.add(track.path)
            added += 1

        if added:
            self._refresh_pl()
            self.save_config()
            self.log(
                f"Folder watch: {added} new track(s) added from "
                f"{os.path.basename(folder.rstrip(os.sep)) or folder}."
            )

        if error_message:
            self.log(f"Folder watch error ({folder}): {error_message}")

        self._refresh_folder_monitors()
        return False

    def _stop_folder_monitors(self):
        for source_id in list(self._folder_rescan_sources.values()):
            try:
                GLib.source_remove(source_id)
            except Exception:
                pass
        self._folder_rescan_sources.clear()

        for monitor in list(self._folder_monitors.values()):
            try:
                monitor.cancel()
            except Exception:
                pass
        self._folder_monitors.clear()
        self._folder_scan_in_progress.clear()
