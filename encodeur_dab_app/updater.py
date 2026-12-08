"""Update check / download / install from the GitHub releases (no GTK here).

Only the latest published release is offered (no draft, no pre-release). The .deb is
downloaded to a private temporary directory, its SHA-256 checked against the release
(asset digest, or the .sha256 file published beside it), then installed with
`pkexec apt-get install` (desktop password prompt). Running from a source checkout:
check only, no install.
"""

import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import urllib.request

from .version import __version__

REPO = "DABodr/ODR-Media-Player"
LATEST_URL = f"https://api.github.com/repos/{REPO}/releases/latest"
INSTALLED_APP_DIR = "/usr/share/odr-media-player"
LAUNCHER = "/usr/bin/odr-media-player"
USER_AGENT = f"odr-media-player/{__version__}"
_VERSION_RE = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)$")


class UpdateError(Exception):
    pass


def parse_version(text):
    match = _VERSION_RE.match((text or "").strip())
    return tuple(int(x) for x in match.groups()) if match else None


def is_newer(candidate, current=__version__):
    a, b = parse_version(candidate), parse_version(current)
    return bool(a and b and a > b)


def is_installed_package(app_file):
    return os.path.realpath(os.path.dirname(os.path.abspath(app_file))) == INSTALLED_APP_DIR


def _get(url, timeout, accept="application/vnd.github+json"):
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": accept})
    return urllib.request.urlopen(request, timeout=timeout)


def release_info(data):
    """Normalise a GitHub release JSON: version, .deb asset, expected SHA-256 source."""
    version = (data.get("tag_name") or "").lstrip("v")
    if not parse_version(version):
        raise UpdateError(f"Unexpected release tag: {data.get('tag_name')!r}")
    assets = data.get("assets") or []
    deb = next((a for a in assets if str(a.get("name", "")).endswith("_all.deb")), None)
    sha_file = None
    if deb:
        sha_file = next((a for a in assets if a.get("name") == deb["name"] + ".sha256"), None)
    digest = str((deb or {}).get("digest") or "")
    return {
        "version": version,
        "notes": (data.get("body") or "").strip(),
        "page": data.get("html_url") or f"https://github.com/{REPO}/releases",
        "deb_name": deb["name"] if deb else "",
        "deb_url": deb.get("browser_download_url", "") if deb else "",
        "sha256": digest.split(":", 1)[1].lower() if digest.startswith("sha256:") else "",
        "sha256_url": sha_file.get("browser_download_url", "") if sha_file else "",
    }


def fetch_latest(timeout=10):
    try:
        with _get(LATEST_URL, timeout) as response:
            data = json.loads(response.read().decode("utf-8"))
    except Exception as exc:
        raise UpdateError(f"Cannot reach GitHub: {exc}") from exc
    return release_info(data)


def _expected_sha256(info, timeout):
    if info.get("sha256"):
        return info["sha256"]
    if info.get("sha256_url"):
        with _get(info["sha256_url"], timeout, accept="application/octet-stream") as response:
            text = response.read(4096).decode("utf-8", "replace")
        match = re.search(r"\b([0-9a-fA-F]{64})\b", text)
        if match:
            return match.group(1).lower()
    raise UpdateError("The release gives no SHA-256 for the package: not installed.")


def download(info, timeout=60, progress=None):
    """Download the .deb into a new private directory; returns its path (checked)."""
    if not info.get("deb_url") or not re.fullmatch(r"[\w.+-]+_all\.deb", info.get("deb_name", "")):
        raise UpdateError("This release has no .deb package.")
    expected = _expected_sha256(info, timeout)
    directory = tempfile.mkdtemp(prefix="odr-media-player-update-")
    os.chmod(directory, 0o755)   # apt's sandbox user must be able to read the file
    path = os.path.join(directory, info["deb_name"])
    digest = hashlib.sha256()
    try:
        with _get(info["deb_url"], timeout, accept="application/octet-stream") as response, \
                open(path, "wb") as handle:
            total = int(response.headers.get("Content-Length") or 0)
            done = 0
            while True:
                chunk = response.read(65536)
                if not chunk:
                    break
                handle.write(chunk)
                digest.update(chunk)
                done += len(chunk)
                if progress:
                    progress(done, total)
        os.chmod(path, 0o644)
        if digest.hexdigest() != expected:
            raise UpdateError("Downloaded package does not match the release SHA-256: not installed.")
    except BaseException:
        shutil.rmtree(directory, ignore_errors=True)
        raise
    return path


def install_command(deb_path):
    return ["pkexec", "apt-get", "install", "-y", "--allow-downgrades", deb_path]


def install(deb_path):
    """Blocking: runs pkexec apt-get (the desktop asks for the password)."""
    if not shutil.which("pkexec"):
        raise UpdateError(
            "pkexec is not available. Install the package from a terminal:\n"
            f"sudo apt install {deb_path}"
        )
    result = subprocess.run(install_command(deb_path), capture_output=True, text=True, check=False)
    if result.returncode in (126, 127):
        raise UpdateError("Installation cancelled (password not given).")
    if result.returncode != 0:
        tail = "\n".join((result.stderr or result.stdout or "").strip().splitlines()[-8:])
        raise UpdateError(f"apt-get failed (code {result.returncode}):\n{tail}")
    shutil.rmtree(os.path.dirname(deb_path), ignore_errors=True)
