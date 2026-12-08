"""Playlist tree view: groups, selection, drag and drop, refresh.

Mixin of the main window (odr_fileplayer.ODRFilePlayer): methods use the window state."""

import os
import random
from gi.repository import GLib, Gdk, Gio, Gtk
from .app_config import (
    REPEAT_MODE_ALL,
    REPEAT_MODE_FOLDER,
    REPEAT_MODE_OFF,
    normalize_repeat_mode,
)
from .media import probe_audio_tags, should_ignore_audio_file
from .player import (
    build_playlist_entry,
    is_pulse_monitor_source,
    is_pulse_source,
    is_stream_url,
    now_playing_label,
)
from .theme import COLORS as THEME_COLORS


class PlaylistViewMixin:
    # ============================================================
    # DÉTECTION LOOPBACK
    # ============================================================
    # ============================================================
    # PLAYLIST
    # ============================================================
    def _playlist_group_key(self, track):
        if track is None:
            return self.PLAYLIST_GROUP_MISC
        if is_pulse_monitor_source(track.path):
            return self.PLAYLIST_GROUP_APP_AUDIO
        if is_pulse_source(track.path):
            return self.PLAYLIST_GROUP_AUDIO_INPUTS
        if is_stream_url(track.path):
            return self.PLAYLIST_GROUP_STREAMS
        folder = os.path.dirname(track.path or "").strip()
        if folder:
            return f"{self.PLAYLIST_GROUP_PREFIX_FOLDER}{folder}"
        return self.PLAYLIST_GROUP_MISC

    def _playlist_group_label(self, group_key, count):
        if group_key.startswith(self.PLAYLIST_GROUP_PREFIX_FOLDER):
            folder_path = group_key[len(self.PLAYLIST_GROUP_PREFIX_FOLDER):]
            name = os.path.basename(folder_path.rstrip(os.sep)) or folder_path or "Music folder"
        elif group_key == self.PLAYLIST_GROUP_STREAMS:
            name = "Stream URLs"
        elif group_key == self.PLAYLIST_GROUP_APP_AUDIO:
            name = "App audio"
        elif group_key == self.PLAYLIST_GROUP_AUDIO_INPUTS:
            name = "Audio inputs"
        else:
            name = "Other sources"
        suffix = "track" if count == 1 else "tracks"
        return f"{name}  ({count} {suffix})"

    def _playlist_group_default_expanded(self, group_key):
        return not group_key.startswith(self.PLAYLIST_GROUP_PREFIX_FOLDER)

    def _playlist_group_enabled_state(self, group_key):
        return bool(self.playlist_group_enabled.get(group_key, True))

    def _is_track_enabled(self, track):
        return self._playlist_group_enabled_state(self._playlist_group_key(track))

    def _is_local_audio_track(self, track):
        return track is not None and not is_stream_url(track.path) and os.path.isfile(track.path)

    def _watched_folder_paths(self):
        folders = []
        seen = set()
        for folder in self.playlist_folder_roots:
            folder = (folder or "").strip()
            if not folder or not os.path.isdir(folder) or folder in seen:
                continue
            seen.add(folder)
            folders.append(folder)
        for track in self.playlist:
            if not self._is_local_audio_track(track):
                continue
            folder = os.path.dirname(track.path or "").strip()
            if not folder or not os.path.isdir(folder) or folder in seen:
                continue
            seen.add(folder)
            folders.append(folder)
        return folders

    def _is_relevant_audio_path(self, path):
        if not path:
            return False
        if should_ignore_audio_file(path):
            return False
        return os.path.splitext(path)[1].lower() in self.AUDIO_EXTENSIONS

    def _add_playlist_folder_root(self, folder):
        folder = (folder or "").strip()
        if not folder or not os.path.isdir(folder):
            return
        if folder not in self.playlist_folder_roots:
            self.playlist_folder_roots.append(folder)

    def _ensure_folder_monitor(self, folder):
        folder = (folder or "").strip()
        if not folder or not os.path.isdir(folder):
            return False
        if folder in self._folder_monitors:
            return False
        try:
            monitor = Gio.File.new_for_path(folder).monitor_directory(
                Gio.FileMonitorFlags.WATCH_MOVES,
                None,
            )
        except Exception as exc:
            self.log(f"Folder watch unavailable for {folder}: {exc}")
            return False
        monitor.connect("changed", self._on_folder_monitor_changed, folder)
        self._folder_monitors[folder] = monitor
        return True

    def _playable_indices(self):
        return [i for i, track in enumerate(self.playlist) if self._is_track_enabled(track)]

    def _playable_indices_for_group(self, group_key):
        if not group_key:
            return []
        return [
            i
            for i, track in enumerate(self.playlist)
            if self._is_track_enabled(track) and self._playlist_group_key(track) == group_key
        ]

    def _first_playable_index(self):
        playable = self._playable_indices()
        return playable[0] if playable else None

    def _ensure_playable_current(self):
        if 0 <= self.playlist.current_idx < len(self.playlist):
            current = self.playlist.current_track()
            if current is not None and self._is_track_enabled(current):
                return self.playlist.current_idx
        first = self._first_playable_index()
        self.playlist.current_idx = -1 if first is None else first
        return first

    def _repeat_mode_label(self, mode):
        mode = normalize_repeat_mode(mode)
        for option_mode, label in self.REPEAT_MODE_OPTIONS:
            if option_mode == mode:
                return label
        return "Repeat off"

    def _set_repeat_mode(self, mode):
        self.repeat_mode = normalize_repeat_mode(mode)
        if hasattr(self, "lbl_repeat_mode") and self.lbl_repeat_mode is not None:
            self.lbl_repeat_mode.set_text(self._repeat_mode_label(self.repeat_mode))

    def on_repeat_mode_selected(self, _btn, mode):
        self._set_repeat_mode(mode)
        if hasattr(self, "repeat_mode_popover") and self.repeat_mode_popover is not None:
            self.repeat_mode_popover.popdown()

    def _repeat_mode(self):
        return normalize_repeat_mode(getattr(self, "repeat_mode", REPEAT_MODE_OFF))

    def _next_playable_index(self, shuffle_enabled=False, repeat_mode=REPEAT_MODE_OFF):
        playable = self._playable_indices()
        if not playable:
            return None
        current_idx = self.playlist.current_idx
        current_track = self.playlist.current_track()
        if repeat_mode == REPEAT_MODE_FOLDER and current_track is not None:
            group_key = self._playlist_group_key(current_track)
            scoped_playable = self._playable_indices_for_group(group_key)
            if scoped_playable:
                if shuffle_enabled:
                    return random.choice(scoped_playable)
                for idx in scoped_playable:
                    if idx > current_idx:
                        return idx
                return scoped_playable[0]
        if shuffle_enabled:
            return random.choice(playable)
        for idx in playable:
            if idx > current_idx:
                return idx
        if repeat_mode == REPEAT_MODE_ALL:
            return playable[0]
        return None

    def _previous_playable_index(self):
        playable = self._playable_indices()
        if not playable:
            return None
        current_idx = self.playlist.current_idx
        previous = [idx for idx in playable if idx < current_idx]
        if previous:
            return previous[-1]
        return playable[0]

    def _now_playing_markup(self, track=None):
        if track is None:
            return "—"

        base_label = GLib.markup_escape_text(now_playing_label(track))
        if is_pulse_monitor_source(track.path):
            return f"{base_label} <b>- App audio</b>"
        if is_pulse_source(track.path):
            return f"{base_label} <b>- Audio input</b>"
        if is_stream_url(track.path):
            suffix = "<b>- Stream URL</b>"
            if not track.manual_metadata and not self.runtime.stream_live_metadata_seen:
                suffix += f" <span foreground='{THEME_COLORS['orange']}'><i>no live stream metadata</i></span>"
            return f"{base_label} {suffix}"

        folder = os.path.basename(os.path.dirname(track.path.rstrip(os.sep)))
        folder = (folder or "").strip()
        if not folder:
            return base_label
        folder_markup = GLib.markup_escape_text(folder)
        return f"{base_label} <b>- {folder_markup}</b>"

    def _set_now_playing_label(self, track=None):
        self.lbl_now.set_markup(self._now_playing_markup(track))

    def _is_live_playlist_track(self, track):
        if track is None:
            return False
        path = track.path or ""
        return (
            is_stream_url(path)
            or is_pulse_source(path)
            or is_pulse_monitor_source(path)
        )

    def _cancel_pending_player_recovery(self):
        source_id = getattr(self, "_player_recovery_source_id", 0)
        if not source_id:
            return
        try:
            GLib.source_remove(source_id)
        except Exception:
            pass
        self._player_recovery_source_id = 0

    def _cancel_pending_encoder_recovery(self):
        source_id = getattr(self, "_encoder_recovery_source_id", 0)
        if not source_id:
            return
        try:
            GLib.source_remove(source_id)
        except Exception:
            pass
        self._encoder_recovery_source_id = 0
        self._encoder_recovery_deadline = 0.0

    def _reset_playback_display(self):
        self._highlight_current(-1)
        self._set_now_playing_label()
        self._reset_player_seek_scale()
        self.btn_play.set_label("▶  Play")
        self.write_dls_file()
        self._update_sls_source_preview()
        self._update_monitor()

    def _apply_disabled_playlist_state(self):
        was_running = self.runtime.proc_player is not None
        old_index = self.playlist.current_idx
        current_track = self.playlist.current_track()
        current_disabled = current_track is not None and not self._is_track_enabled(current_track)
        replacement = self._ensure_playable_current()
        if current_disabled:
            self.playlist.current_idx = old_index
            replacement = self._next_playable_index(
                self.chk_shuffle.get_active(),
                self._repeat_mode(),
            )
            if replacement is None:
                replacement = self._first_playable_index()
            self.playlist.current_idx = -1 if replacement is None else replacement
        if not current_disabled:
            self._refresh_pl()
            return

        if self.runtime.proc_player is not None:
            self.playlist.manual_skip = True
            self._stop_player()
            self.runtime.reset_player_recovery()

        if replacement is None:
            self.playlist.stop()
            self._reset_playback_display()
            self._refresh_pl()
            return

        self._refresh_pl()
        if was_running and self.runtime.loop_card >= 0 and not self.playlist.paused:
            self._play_track(replacement)

    def _playlist_toggle_cell_data(self, column, cell, model, tree_iter, data=None):
        is_group = bool(model[tree_iter][4])
        cell.set_property("visible", is_group)
        cell.set_property("activatable", is_group)
        if is_group:
            cell.set_property("active", bool(model[tree_iter][5]))

    def _playlist_text_cell_data(self, column, cell, model, tree_iter, data=None):
        text = str(model[tree_iter][2] or "")
        is_current = bool(model[tree_iter][3])
        is_group = bool(model[tree_iter][4])
        enabled = bool(model[tree_iter][5])
        selection = self.tv_pl.get_selection() if hasattr(self, "tv_pl") else None
        is_selected = bool(selection.iter_is_selected(tree_iter)) if selection is not None else False

        cell.set_property("text", text)
        cell.set_property("weight", 700 if is_group else 400)

        if is_selected:
            cell.set_property("foreground-set", False)
            cell.set_property("background-set", False)
            return

        cell.set_property("foreground-set", True)
        cell.set_property(
            "foreground",
            THEME_COLORS["faint"] if not enabled else (THEME_COLORS["strong"] if is_group else THEME_COLORS["text"]),
        )
        cell.set_property("background-set", bool(is_current and not is_group))
        if is_current and not is_group:
            cell.set_property("background", THEME_COLORS["green_dark"])
            cell.set_property("foreground", "#ffffff")

    def on_playlist_group_toggled(self, cell, path):
        try:
            tree_iter = self.store_pl.get_iter(path)
        except Exception:
            return
        if tree_iter is None or not bool(self.store_pl[tree_iter][4]):
            return

        group_key = str(self.store_pl[tree_iter][1] or "")
        new_state = not bool(self.store_pl[tree_iter][5])
        self.playlist_group_enabled[group_key] = new_state
        self._refresh_pl()
        self.save_config()

        current = self.playlist.current_track()
        if current is not None and self._playlist_group_key(current) == group_key and not new_state:
            self._apply_disabled_playlist_state()

    def on_playlist_row_expanded(self, treeview, tree_iter, tree_path):
        if tree_iter is None or not bool(self.store_pl[tree_iter][4]):
            return
        group_key = str(self.store_pl[tree_iter][1] or "")
        self.playlist_group_expanded[group_key] = True

    def on_playlist_row_collapsed(self, treeview, tree_iter, tree_path):
        if tree_iter is None or not bool(self.store_pl[tree_iter][4]):
            return
        group_key = str(self.store_pl[tree_iter][1] or "")
        self.playlist_group_expanded[group_key] = False

    def _first_child_path(self, parent_iter):
        if parent_iter is None:
            return None
        child = self.store_pl.iter_children(parent_iter)
        if child is None:
            return None
        return self.store_pl.get_path(child)

    def _last_child_path(self, parent_iter):
        if parent_iter is None:
            return None
        child = self.store_pl.iter_children(parent_iter)
        last_child = None
        while child is not None:
            last_child = child
            child = self.store_pl.iter_next(child)
        if last_child is None:
            return None
        return self.store_pl.get_path(last_child)

    def _copy_tree_path(self, path):
        if path is None:
            return None
        try:
            return Gtk.TreePath.new_from_string(path.to_string())
        except Exception:
            return None

    def _reset_playlist_drag_state(self):
        self._playlist_drag_source_path = None
        self._playlist_drag_start = None
        self._playlist_drag_active = False
        if hasattr(self, "tv_pl"):
            try:
                self.tv_pl.set_drag_dest_row(None, Gtk.TreeViewDropPosition.BEFORE)
            except Exception:
                pass

    def _normalize_playlist_drop(self, source_path, dest_path, position):
        if source_path is None or dest_path is None:
            return None, None
        try:
            source_iter = self.store_pl.get_iter(source_path)
            dest_iter = self.store_pl.get_iter(dest_path)
        except Exception:
            return None, None
        if source_iter is None or dest_iter is None:
            return None, None

        source_is_group = bool(self.store_pl[source_iter][4])
        dest_is_group = bool(self.store_pl[dest_iter][4])
        use_before = position in (
            Gtk.TreeViewDropPosition.BEFORE,
            Gtk.TreeViewDropPosition.INTO_OR_BEFORE,
        )
        normalized_position = (
            Gtk.TreeViewDropPosition.BEFORE if use_before else Gtk.TreeViewDropPosition.AFTER
        )

        if source_is_group:
            if not dest_is_group:
                parent_iter = self.store_pl.iter_parent(dest_iter)
                if parent_iter is not None:
                    dest_iter = parent_iter
            return self.store_pl.get_path(dest_iter), normalized_position

        source_group_key = str(self.store_pl[source_iter][1] or "")
        if dest_is_group:
            dest_group_key = str(self.store_pl[dest_iter][1] or "")
            if source_group_key != dest_group_key:
                return None, None
            target_path = self._first_child_path(dest_iter) if use_before else self._last_child_path(dest_iter)
            if target_path is None:
                return None, None
            return target_path, normalized_position

        dest_group_key = str(self.store_pl[dest_iter][1] or "")
        if source_group_key != dest_group_key:
            return None, None
        return self.store_pl.get_path(dest_iter), normalized_position

    def on_playlist_button_press(self, treeview, event):
        if int(getattr(event, "button", 0) or 0) != 1:
            self._reset_playlist_drag_state()
            return False
        path_info = treeview.get_path_at_pos(int(event.x), int(event.y))
        if not path_info:
            self._reset_playlist_drag_state()
            return False
        selection = treeview.get_selection()
        _, selected_paths = selection.get_selected_rows()
        if len(selected_paths) > 1:
            self._reset_playlist_drag_state()
            return False
        source_path = self._copy_tree_path(path_info[0])
        if source_path is None:
            self._reset_playlist_drag_state()
            return False
        self._playlist_drag_source_path = source_path
        self._playlist_drag_start = (int(event.x), int(event.y))
        self._playlist_drag_active = False
        return False

    def on_playlist_motion_notify(self, treeview, event):
        if self._playlist_drag_source_path is None or self._playlist_drag_start is None:
            return False
        if not (int(getattr(event, "state", 0) or 0) & int(Gdk.ModifierType.BUTTON1_MASK)):
            return False
        start_x, start_y = self._playlist_drag_start
        current_x = int(event.x)
        current_y = int(event.y)
        if not self._playlist_drag_active:
            if not treeview.drag_check_threshold(start_x, start_y, current_x, current_y):
                return False
            self._playlist_drag_active = True

        dest = treeview.get_dest_row_at_pos(current_x, current_y)
        if not dest:
            path_info = treeview.get_path_at_pos(current_x, current_y)
            if not path_info:
                return False
            dest = (path_info[0], Gtk.TreeViewDropPosition.AFTER)
        dest_path, position = self._normalize_playlist_drop(self._playlist_drag_source_path, dest[0], dest[1])
        if dest_path is not None:
            treeview.set_drag_dest_row(dest_path, position)
        return False

    def on_playlist_button_release(self, treeview, event):
        if int(getattr(event, "button", 0) or 0) != 1:
            return False
        source_path = self._playlist_drag_source_path
        was_dragging = self._playlist_drag_active
        self._reset_playlist_drag_state()
        if source_path is None or not was_dragging:
            return False

        dest = treeview.get_dest_row_at_pos(int(event.x), int(event.y))
        if not dest:
            path_info = treeview.get_path_at_pos(int(event.x), int(event.y))
            if not path_info:
                return False
            dest = (path_info[0], Gtk.TreeViewDropPosition.AFTER)
        dest_path, position = self._normalize_playlist_drop(source_path, dest[0], dest[1])
        if dest_path is None:
            self.log("Drag-and-drop ignored: tracks can only be moved inside their own group.")
            return False
        self._apply_playlist_drag_drop(source_path, dest_path, position)
        return False

    def _apply_playlist_drag_drop(self, source_path, dest_path, position):
        try:
            source_iter = self.store_pl.get_iter(source_path)
            dest_iter = self.store_pl.get_iter(dest_path)
        except Exception:
            return False
        if source_iter is None or dest_iter is None:
            return False

        before = position == Gtk.TreeViewDropPosition.BEFORE
        source_is_group = bool(self.store_pl[source_iter][4])
        if source_is_group:
            source_group_key = str(self.store_pl[source_iter][1] or "")
            dest_group_iter = dest_iter if bool(self.store_pl[dest_iter][4]) else self.store_pl.iter_parent(dest_iter)
            if dest_group_iter is None:
                return False
            dest_group_key = str(self.store_pl[dest_group_iter][1] or "")
            return self._move_group_to_drop(source_group_key, dest_group_key, before)

        source_idx = int(self.store_pl[source_iter][0])
        dest_idx = int(self.store_pl[dest_iter][0])
        return self._move_track_to_drop(source_idx, dest_idx, before)

    def on_playlist_rows_reordered(self, model, tree_path, tree_iter, new_order):
        if self._playlist_model_refreshing or self._playlist_reorder_sync_pending:
            return
        self._playlist_reorder_sync_pending = True
        GLib.idle_add(self._sync_playlist_from_tree_model)

    def _selected_tracks_from_view(self):
        tracks = []
        for idx in self._selected_indices():
            if 0 <= idx < len(self.playlist):
                tracks.append(self.playlist[idx])
        return tracks

    def _sync_playlist_from_tree_model(self):
        self._playlist_reorder_sync_pending = False
        if self._playlist_model_refreshing:
            return False

        previous_tracks = list(self.playlist.tracks)
        current_track = self.playlist.current_track()
        selected_tracks = self._selected_tracks_from_view()
        reordered_tracks = []
        next_group_enabled = {}
        next_group_expanded = {}
        invalid_cross_group_move = False

        root_iter = self.store_pl.get_iter_first()
        while root_iter:
            if not bool(self.store_pl[root_iter][4]):
                self._refresh_pl()
                self._select_tracks(selected_tracks)
                return False

            group_key = str(self.store_pl[root_iter][1] or "")
            next_group_enabled[group_key] = bool(self.store_pl[root_iter][5])
            path = self.store_pl.get_path(root_iter)
            next_group_expanded[group_key] = bool(path is not None and self.tv_pl.row_expanded(path))

            child = self.store_pl.iter_children(root_iter)
            while child:
                if bool(self.store_pl[child][4]) or self.store_pl.iter_children(child) is not None:
                    self._refresh_pl()
                    self._select_tracks(selected_tracks)
                    return False
                idx = int(self.store_pl[child][0])
                if 0 <= idx < len(previous_tracks):
                    track = previous_tracks[idx]
                    if self._playlist_group_key(track) != group_key:
                        invalid_cross_group_move = True
                    else:
                        reordered_tracks.append(track)
                child = self.store_pl.iter_next(child)
            root_iter = self.store_pl.iter_next(root_iter)

        if invalid_cross_group_move:
            self.log("Drag-and-drop ignored: tracks can only be reordered inside their own group.")
            self._refresh_pl()
            self._select_tracks(selected_tracks)
            return False

        if len(reordered_tracks) != len(previous_tracks):
            self._refresh_pl()
            self._select_tracks(selected_tracks)
            return False

        self.playlist.tracks = reordered_tracks
        self.playlist_group_enabled = next_group_enabled
        self.playlist_group_expanded = next_group_expanded
        self._restore_current_track_index(current_track, fallback_idx=0)
        self._ensure_playable_current()
        self._refresh_pl()
        self._select_tracks(selected_tracks)
        self.save_config()
        return False

    def _selected_indices(self):
        sel = self.tv_pl.get_selection()
        model, paths = sel.get_selected_rows()
        indices = []
        for path in paths:
            try:
                it = model.get_iter(path)
            except Exception:
                continue
            indices.extend(self._collect_track_indices_from_iter(model, it))
        return sorted(set(indices))

    def _selected_group_keys(self):
        sel = self.tv_pl.get_selection()
        model, paths = sel.get_selected_rows()
        keys = set()
        for path in paths:
            try:
                tree_iter = model.get_iter(path)
            except Exception:
                continue
            if tree_iter is None:
                continue
            group_key = str(model[tree_iter][1] or "")
            if group_key:
                keys.add(group_key)
        return keys

    def _selected_group_row_count(self):
        sel = self.tv_pl.get_selection()
        model, paths = sel.get_selected_rows()
        count = 0
        for path in paths:
            try:
                tree_iter = model.get_iter(path)
            except Exception:
                continue
            if tree_iter is not None and bool(model[tree_iter][4]):
                count += 1
        return count

    def _selection_contains_group_row(self):
        sel = self.tv_pl.get_selection()
        model, paths = sel.get_selected_rows()
        for path in paths:
            try:
                tree_iter = model.get_iter(path)
            except Exception:
                continue
            if tree_iter is not None and bool(model[tree_iter][4]):
                return True
        return False

    def _selected_group_rows_in_order(self):
        sel = self.tv_pl.get_selection()
        model, paths = sel.get_selected_rows()
        keys = []
        for path in paths:
            try:
                tree_iter = model.get_iter(path)
            except Exception:
                continue
            if tree_iter is None or not bool(model[tree_iter][4]):
                continue
            group_key = str(model[tree_iter][1] or "")
            if group_key and group_key not in keys:
                keys.append(group_key)
        return keys

    def _selected_single_track_index(self):
        sel = self.tv_pl.get_selection()
        model, paths = sel.get_selected_rows()
        if len(paths) != 1:
            return None
        try:
            tree_iter = model.get_iter(paths[0])
        except Exception:
            return None
        if tree_iter is None or bool(model[tree_iter][4]):
            return None
        idx = int(model[tree_iter][0])
        return idx if 0 <= idx < len(self.playlist) else None

    def _collect_track_indices_from_iter(self, model, tree_iter):
        if tree_iter is None:
            return []
        if not bool(model[tree_iter][4]):
            idx = int(model[tree_iter][0])
            return [idx] if 0 <= idx < len(self.playlist) else []

        indices = []
        child = model.iter_children(tree_iter)
        while child:
            indices.extend(self._collect_track_indices_from_iter(model, child))
            child = model.iter_next(child)
        return indices

    def _walk_playlist_rows(self, callback):
        def walk(tree_iter):
            while tree_iter:
                callback(tree_iter)
                child = self.store_pl.iter_children(tree_iter)
                if child:
                    walk(child)
                tree_iter = self.store_pl.iter_next(tree_iter)
        root = self.store_pl.get_iter_first()
        if root:
            walk(root)

    def _prune_playlist_group_state(self):
        current_keys = {self._playlist_group_key(track) for track in self.playlist}
        self.playlist_group_enabled = {
            key: bool(value)
            for key, value in self.playlist_group_enabled.items()
            if key in current_keys
        }
        self.playlist_group_expanded = {
            key: bool(value)
            for key, value in self.playlist_group_expanded.items()
            if key in current_keys
        }

    def _restore_current_track_index(self, current_track, fallback_idx=-1):
        if not self.playlist.tracks:
            self.playlist.current_idx = -1
            return
        if current_track in self.playlist.tracks:
            self.playlist.current_idx = self.playlist.tracks.index(current_track)
            return
        self.playlist.current_idx = max(0, min(fallback_idx, len(self.playlist.tracks) - 1))

    def _select_tracks(self, tracks):
        selection = self.tv_pl.get_selection()
        selection.unselect_all()
        selected_ids = {id(track) for track in tracks}
        def maybe_select(tree_iter):
            if bool(self.store_pl[tree_iter][4]):
                return
            idx = int(self.store_pl[tree_iter][0])
            if 0 <= idx < len(self.playlist) and id(self.playlist[idx]) in selected_ids:
                selection.select_iter(tree_iter)
        self._walk_playlist_rows(maybe_select)

    def _select_group_rows(self, group_keys):
        selection = self.tv_pl.get_selection()
        selection.unselect_all()
        target_keys = set(group_keys)

        def maybe_select(tree_iter):
            if not bool(self.store_pl[tree_iter][4]):
                return
            group_key = str(self.store_pl[tree_iter][1] or "")
            if group_key in target_keys:
                selection.select_iter(tree_iter)

        self._walk_playlist_rows(maybe_select)

    def _playlist_scroll_value(self):
        if not hasattr(self, "scroll_pl"):
            return None
        try:
            return self.scroll_pl.get_vadjustment().get_value()
        except Exception:
            return None

    def _restore_playlist_scroll_value(self, value):
        if value is None or not hasattr(self, "scroll_pl"):
            return False
        try:
            adjustment = self.scroll_pl.get_vadjustment()
            lower = adjustment.get_lower()
            upper = max(lower, adjustment.get_upper() - adjustment.get_page_size())
            adjustment.set_value(max(lower, min(value, upper)))
        except Exception:
            pass
        return False

    def _refresh_playlist_track_row(self, idx):
        if idx < 0 or idx >= len(self.playlist):
            return

        def update_row(tree_iter):
            if bool(self.store_pl[tree_iter][4]):
                return
            row_idx = int(self.store_pl[tree_iter][0])
            if row_idx != idx:
                return
            self.store_pl.set(
                tree_iter,
                2,
                build_playlist_entry(row_idx, self.playlist[row_idx]),
                3,
                row_idx == self.playlist.current_idx,
            )

        self._walk_playlist_rows(update_row)

    def _move_selected_groups(self, direction):
        if direction not in (-1, 1):
            return False

        selected_keys = self._selected_group_rows_in_order()
        if not selected_keys:
            return False

        grouped_tracks = {}
        ordered_groups = []
        for track in self.playlist:
            group_key = self._playlist_group_key(track)
            if group_key not in grouped_tracks:
                grouped_tracks[group_key] = []
                ordered_groups.append(group_key)
            grouped_tracks[group_key].append(track)

        if not ordered_groups:
            return False

        selected_set = set(selected_keys)
        positions = [idx for idx, key in enumerate(ordered_groups) if key in selected_set]
        if not positions:
            return False
        if direction < 0 and positions[0] == 0:
            return False
        if direction > 0 and positions[-1] == len(ordered_groups) - 1:
            return False

        if direction < 0:
            for idx in positions:
                if ordered_groups[idx - 1] in selected_set:
                    continue
                ordered_groups[idx - 1], ordered_groups[idx] = ordered_groups[idx], ordered_groups[idx - 1]
        else:
            for idx in reversed(positions):
                if ordered_groups[idx + 1] in selected_set:
                    continue
                ordered_groups[idx], ordered_groups[idx + 1] = ordered_groups[idx + 1], ordered_groups[idx]

        current_track = self.playlist.current_track()
        reordered_tracks = []
        for group_key in ordered_groups:
            reordered_tracks.extend(grouped_tracks.get(group_key, []))

        if len(reordered_tracks) != len(self.playlist.tracks):
            return False

        self.playlist.tracks = reordered_tracks
        self._restore_current_track_index(current_track, fallback_idx=0)
        self.save_config()
        return True

    def _move_group_to_drop(self, source_group_key, dest_group_key, before):
        if not source_group_key or not dest_group_key or source_group_key == dest_group_key:
            return False

        grouped_tracks = {}
        ordered_groups = []
        for track in self.playlist:
            group_key = self._playlist_group_key(track)
            if group_key not in grouped_tracks:
                grouped_tracks[group_key] = []
                ordered_groups.append(group_key)
            grouped_tracks[group_key].append(track)

        if source_group_key not in grouped_tracks or dest_group_key not in grouped_tracks:
            return False

        current_track = self.playlist.current_track()
        ordered_groups.remove(source_group_key)
        dest_index = ordered_groups.index(dest_group_key)
        insert_index = dest_index if before else dest_index + 1
        ordered_groups.insert(insert_index, source_group_key)

        reordered_tracks = []
        for group_key in ordered_groups:
            reordered_tracks.extend(grouped_tracks.get(group_key, []))

        if len(reordered_tracks) != len(self.playlist.tracks):
            return False

        self.playlist.tracks = reordered_tracks
        self._restore_current_track_index(current_track, fallback_idx=0)
        self._refresh_pl()
        self._select_group_rows([source_group_key])
        self.save_config()
        return True

    def _move_track_to_drop(self, source_idx, dest_idx, before):
        if source_idx < 0 or dest_idx < 0:
            return False
        if source_idx >= len(self.playlist.tracks) or dest_idx >= len(self.playlist.tracks):
            return False

        tracks = list(self.playlist.tracks)
        source_track = tracks[source_idx]
        dest_track = tracks[dest_idx]
        if self._playlist_group_key(source_track) != self._playlist_group_key(dest_track):
            return False

        current_track = self.playlist.current_track()
        moving_track = tracks.pop(source_idx)
        if source_idx < dest_idx:
            dest_idx -= 1
        insert_idx = dest_idx if before else dest_idx + 1
        insert_idx = max(0, min(insert_idx, len(tracks)))
        tracks.insert(insert_idx, moving_track)

        self.playlist.tracks = tracks
        self._restore_current_track_index(current_track, fallback_idx=insert_idx)
        self._refresh_pl()
        self._select_tracks([moving_track])
        self.save_config()
        return True

    def _refresh_pl(self):
        current = self.playlist.current_idx
        scroll_value = self._playlist_scroll_value()
        groups = []
        grouped_tracks = {}
        for i, track in enumerate(self.playlist):
            group_key = self._playlist_group_key(track)
            if group_key not in grouped_tracks:
                grouped_tracks[group_key] = []
                groups.append(group_key)
            grouped_tracks[group_key].append((i, track))

        self.playlist_group_enabled = {
            key: bool(self.playlist_group_enabled.get(key, True))
            for key in groups
        }
        self.playlist_group_expanded = {
            key: bool(self.playlist_group_expanded.get(key, self._playlist_group_default_expanded(key)))
            for key in groups
        }

        self._playlist_model_refreshing = True
        try:
            self.store_pl.clear()
            group_iters = {}
            for group_key in groups:
                tracks = grouped_tracks[group_key]
                enabled = self._playlist_group_enabled_state(group_key)
                group_iter = self.store_pl.append(
                    None,
                    [-1, group_key, self._playlist_group_label(group_key, len(tracks)), False, True, enabled],
                )
                group_iters[group_key] = group_iter
                for i, track in tracks:
                    self.store_pl.append(
                        group_iter,
                        [i, group_key, build_playlist_entry(i, track), i == current, False, enabled],
                    )
        finally:
            self._playlist_model_refreshing = False

        for group_key, group_iter in group_iters.items():
            tree_path = self.store_pl.get_path(group_iter)
            if tree_path is None:
                continue
            should_expand = self.playlist_group_expanded.get(
                group_key,
                self._playlist_group_default_expanded(group_key),
            )
            if should_expand:
                self.tv_pl.expand_row(tree_path, False)
            else:
                self.tv_pl.collapse_row(tree_path)
        GLib.idle_add(self._restore_playlist_scroll_value, scroll_value)
        self._refresh_player_empty_state()
        self._refresh_folder_monitors()

    def _refresh_player_empty_state(self):
        if not hasattr(self, "player_stack"):
            return
        child_name = "playlist" if len(self.playlist) else "empty"
        self.player_stack.set_visible_child_name(child_name)

    def _highlight_current(self, idx):
        def update_row(tree_iter):
            is_group = bool(self.store_pl[tree_iter][4])
            row_idx = int(self.store_pl[tree_iter][0])
            self.store_pl.set_value(tree_iter, 3, (not is_group and row_idx == idx))
        self._walk_playlist_rows(update_row)

    def _get_tags(self, path):
        return probe_audio_tags(path)
