import unittest

from encodeur_dab_app.dls import (
    DLS_MAX_LEN,
    build_dls_content,
    find_top_level,
    sanitize_broadcast_metadata,
    strip_track_number,
)


class StripTrackNumberTest(unittest.TestCase):
    def test_track_numbers_removed(self):
        for raw, expected in [
            ("001_Song", "Song"),
            ("01 - Song", "Song"),
            ("1 - Song", "Song"),
            ("3. Song", "Song"),
            ("07) Song", "Song"),
            ("01-Song", "Song"),
            ("01 Song", "Song"),
            ("  12_ Song", "Song"),
        ]:
            with self.subTest(raw=raw):
                self.assertEqual(strip_track_number(raw), expected)

    def test_names_starting_with_a_number_kept(self):
        for name in [
            "50 Cent",
            "99 Luftballons",
            "3 Doors Down",
            "112",
            "2 Unlimited",
            "10cc",
            "1-800-273-8255",
            "1999",
            "21 Guns",
            "1989 (Taylor's Version)",
        ]:
            with self.subTest(name=name):
                self.assertEqual(strip_track_number(name), name)

    def test_sanitize_both_fields(self):
        self.assertEqual(
            sanitize_broadcast_metadata("50 Cent", "01 - In Da Club"),
            ("50 Cent", "In Da Club"),
        )
        self.assertEqual(sanitize_broadcast_metadata(None, "  a   b  "), ("", "a b"))


class BuildDlsContentTest(unittest.TestCase):
    def test_default_text_when_no_metadata(self):
        self.assertEqual(build_dls_content("Radio X", True, True, "", ""), "Radio X\n")
        self.assertEqual(build_dls_content("Radio X", False, True, "A", "B"), "Radio X\n")

    def test_plain_and_title_only(self):
        self.assertEqual(build_dls_content("", True, False, "Artist", "Title"), "Artist - Title\n")
        self.assertEqual(build_dls_content("", True, True, "", "Title"), "Title\n")

    def test_dl_plus_tags(self):
        out = build_dls_content("", True, True, "Abc", "Hello")
        self.assertIn("DL_PLUS_TAG=4 0 2\n", out)          # artist, length - 1
        self.assertIn("DL_PLUS_TAG=1 6 4\n", out)          # title starts after "Abc - "
        self.assertTrue(out.endswith("Abc - Hello\n"))

    def test_long_text_cut_and_tag_dropped(self):
        artist = "A" * 20
        title = "T" * 200
        out = build_dls_content("", True, True, artist, title)
        text = out.rstrip("\n").split("\n")[-1]
        self.assertEqual(len(text), DLS_MAX_LEN)
        self.assertIn("DL_PLUS_TAG=4 0 19\n", out)
        self.assertNotIn("DL_PLUS_TAG=1", out)              # title cut: no tag past the text

    def test_no_tag_fits_gives_plain_text(self):
        out = build_dls_content("", True, True, "A" * 200, "Title")
        self.assertEqual(out, "A" * DLS_MAX_LEN + "\n")


if __name__ == "__main__":
    unittest.main()


class FindTopLevelTest(unittest.TestCase):
    def test_separator_inside_brackets_ignored(self):
        value = "A (I want you - RmX) + B [x - y]"
        self.assertEqual(find_top_level(value, " - "), -1)

    def test_first_top_level_separator(self):
        value = "Daft Punk - One More Time (Radio - Edit)"
        self.assertEqual(find_top_level(value, " - "), len("Daft Punk"))

    def test_unbalanced_closing_bracket(self):
        self.assertEqual(find_top_level("A) - B", " - "), 2)


class SameArtistTitleTest(unittest.TestCase):
    def test_same_text_sends_title_alone(self):
        out = build_dls_content("Def", True, True, "Dj Giova mix 6", "dj giova MIX 6")
        self.assertEqual(out, "dj giova MIX 6\n")

    def test_different_text_keeps_dl_plus(self):
        out = build_dls_content("Def", True, True, "A", "B")
        self.assertIn("DL_PLUS_TAG=4 0 0", out)
        self.assertTrue(out.endswith("A - B\n"))
