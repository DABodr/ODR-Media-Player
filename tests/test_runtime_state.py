import unittest

from encodeur_dab_app.runtime_state import RuntimeState


class NoteStreamEndTest(unittest.TestCase):
    def setUp(self):
        self.rt = RuntimeState()
        self.rt.player_started_at = 100.0

    def test_second_short_end_plays_next_track(self):
        self.assertFalse(self.rt.note_stream_end("http://x/a.mp3", True, 104.0))
        self.rt.player_started_at = 105.0
        self.assertTrue(self.rt.note_stream_end("http://x/a.mp3", True, 109.0))
        # counter cleared: the next address starts again from zero
        self.assertFalse(self.rt.note_stream_end("http://x/a.mp3", True, 110.0))

    def test_long_play_is_a_live_stream(self):
        self.assertFalse(self.rt.note_stream_end("http://radio/live", True, 104.0))
        self.rt.player_started_at = 105.0
        self.assertFalse(self.rt.note_stream_end("http://radio/live", True, 3605.0))
        self.rt.player_started_at = 3606.0
        self.assertFalse(self.rt.note_stream_end("http://radio/live", True, 3610.0))

    def test_error_is_never_a_file(self):
        self.assertFalse(self.rt.note_stream_end("http://radio/live", False, 101.0))
        self.assertFalse(self.rt.note_stream_end("http://radio/live", False, 102.0))

    def test_other_address_restarts_count(self):
        self.assertFalse(self.rt.note_stream_end("http://x/a.mp3", True, 104.0))
        self.assertFalse(self.rt.note_stream_end("http://x/b.mp3", True, 105.0))

    def test_not_started(self):
        self.rt.player_started_at = 0.0
        self.assertFalse(self.rt.note_stream_end("http://x/a.mp3", True, 1.0))
        self.assertFalse(self.rt.note_stream_end("http://x/a.mp3", True, 2.0))


if __name__ == "__main__":
    unittest.main()
