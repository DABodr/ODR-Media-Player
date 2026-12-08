import os
import tempfile
import unittest
from unittest import mock

from encodeur_dab_app import config_store
from encodeur_dab_app.config_store import atomic_write_text, read_config_file, write_flat_config


class AtomicWriteTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.dir.name, "file.txt")

    def tearDown(self):
        self.dir.cleanup()

    def test_writes_and_replaces(self):
        atomic_write_text(self.path, "one\n")
        atomic_write_text(self.path, "two\n")
        with open(self.path, encoding="utf-8") as handle:
            self.assertEqual(handle.read(), "two\n")
        self.assertEqual(os.listdir(self.dir.name), ["file.txt"])   # no temp file left

    def test_failure_keeps_previous_file(self):
        atomic_write_text(self.path, "previous\n")
        with mock.patch.object(config_store.os, "replace", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                atomic_write_text(self.path, "new\n")
        with open(self.path, encoding="utf-8") as handle:
            self.assertEqual(handle.read(), "previous\n")
        self.assertEqual(os.listdir(self.dir.name), ["file.txt"])


class FlatConfigRoundTripTest(unittest.TestCase):
    def test_round_trip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "sub", "encodeur-dab.conf")
            settings = {"Bitrate": "96", "ZmqOut": "tcp://10.0.0.1:9000", "__sls_logos__": ["/a.png"]}
            write_flat_config(path, settings, ["/music/a.mp3", "http://x/stream"])
            read_settings, playlist, logos = read_config_file(path)
        self.assertEqual(read_settings["Bitrate"], "96")
        self.assertEqual(read_settings["ZmqOut"], "tcp://10.0.0.1:9000")
        self.assertEqual(playlist, ["/music/a.mp3", "http://x/stream"])
        self.assertEqual(logos, ["/a.png"])


class ThemeConfigTest(unittest.TestCase):
    def test_theme_key(self):
        from encodeur_dab_app.app_config import AppConfig
        self.assertEqual(AppConfig.from_storage({}, []).theme, "dark")            # old configs
        self.assertEqual(AppConfig.from_storage({"Theme": "light"}, []).theme, "light")
        self.assertEqual(AppConfig.from_storage({"Theme": "pink"}, []).theme, "dark")
        self.assertEqual(AppConfig(theme="light").to_storage()[0]["Theme"], "light")


if __name__ == "__main__":
    unittest.main()
