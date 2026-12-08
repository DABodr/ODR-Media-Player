import hashlib
import http.server
import os
import shutil
import threading
import unittest
from unittest import mock

from encodeur_dab_app import updater


class VersionTest(unittest.TestCase):
    def test_parse_and_compare(self):
        self.assertEqual(updater.parse_version("v1.2.10"), (1, 2, 10))
        self.assertIsNone(updater.parse_version("1.2"))
        self.assertIsNone(updater.parse_version("1.2.0-rc1"))
        self.assertTrue(updater.is_newer("1.2.0", "1.1.9"))
        self.assertTrue(updater.is_newer("v1.10.0", "1.9.9"))
        self.assertFalse(updater.is_newer("1.1.4", "1.1.4"))
        self.assertFalse(updater.is_newer("1.0.0", "1.1.4"))
        self.assertFalse(updater.is_newer("garbage", "1.1.4"))

    def test_installed_package_detection(self):
        self.assertTrue(updater.is_installed_package("/usr/share/odr-media-player/odr_fileplayer.py"))
        self.assertFalse(updater.is_installed_package("/home/me/src/ODR-Media-Player/odr_fileplayer.py"))


class ReleaseInfoTest(unittest.TestCase):
    def test_digest_and_sha_file(self):
        data = {
            "tag_name": "v1.2.0", "body": "notes", "html_url": "https://x/rel",
            "assets": [
                {"name": "odr-media-player_1.2.0_all.deb", "browser_download_url": "https://x/deb",
                 "digest": "sha256:" + "AB" * 32},
                {"name": "odr-media-player_1.2.0_all.deb.sha256", "browser_download_url": "https://x/sha"},
            ],
        }
        info = updater.release_info(data)
        self.assertEqual(info["version"], "1.2.0")
        self.assertEqual(info["deb_url"], "https://x/deb")
        self.assertEqual(info["sha256"], "ab" * 32)
        self.assertEqual(info["sha256_url"], "https://x/sha")

    def test_old_release_without_assets(self):
        info = updater.release_info({"tag_name": "v1.1.4", "assets": []})
        self.assertEqual((info["deb_url"], info["sha256"], info["sha256_url"]), ("", "", ""))

    def test_bad_tag(self):
        with self.assertRaises(updater.UpdateError):
            updater.release_info({"tag_name": "nightly"})


class _Handler(http.server.BaseHTTPRequestHandler):
    files = {}

    def do_GET(self):
        body = self.files.get(self.path)
        if body is None:
            self.send_response(404)
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class DownloadTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = http.server.HTTPServer(("127.0.0.1", 0), _Handler)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.server.server_port}"
        cls.payload = b"fake deb content" * 1000
        cls.sha = hashlib.sha256(cls.payload).hexdigest()
        _Handler.files = {
            "/pkg.deb": cls.payload,
            "/pkg.deb.sha256": f"{cls.sha}  odr-media-player_9.9.9_all.deb\n".encode(),
        }

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def info(self, **changes):
        info = {"deb_name": "odr-media-player_9.9.9_all.deb", "deb_url": self.base + "/pkg.deb",
                "sha256": "", "sha256_url": self.base + "/pkg.deb.sha256"}
        info.update(changes)
        return info

    def test_download_checked_with_sha_file(self):
        seen = []
        path = updater.download(self.info(), progress=lambda d, t: seen.append((d, t)))
        try:
            with open(path, "rb") as handle:
                self.assertEqual(handle.read(), self.payload)
            self.assertEqual(seen[-1], (len(self.payload), len(self.payload)))
        finally:
            shutil.rmtree(os.path.dirname(path))

    def test_digest_mismatch_removes_file(self):
        created = []
        real_mkdtemp = updater.tempfile.mkdtemp

        def mkdtemp(**kw):
            created.append(real_mkdtemp(**kw))
            return created[-1]
        with mock.patch.object(updater.tempfile, "mkdtemp", side_effect=mkdtemp):
            with self.assertRaises(updater.UpdateError):
                updater.download(self.info(sha256="0" * 64))
        self.assertFalse(os.path.exists(created[0]))

    def test_no_checksum_refused(self):
        with self.assertRaises(updater.UpdateError):
            updater.download(self.info(sha256_url=""))

    def test_unsafe_asset_name_refused(self):
        with self.assertRaises(updater.UpdateError):
            updater.download(self.info(deb_name="../../evil_all.deb"))


class InstallTest(unittest.TestCase):
    def test_command(self):
        self.assertEqual(updater.install_command("/tmp/x/p_all.deb"),
                         ["pkexec", "apt-get", "install", "-y", "--allow-downgrades", "/tmp/x/p_all.deb"])

    def test_cancelled_password(self):
        result = mock.Mock(returncode=126, stdout="", stderr="")
        with mock.patch.object(updater.shutil, "which", return_value="/usr/bin/pkexec"), \
                mock.patch.object(updater.subprocess, "run", return_value=result):
            with self.assertRaisesRegex(updater.UpdateError, "cancelled"):
                updater.install("/tmp/x/p_all.deb")


if __name__ == "__main__":
    unittest.main()
