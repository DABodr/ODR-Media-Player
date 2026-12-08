import configparser
import os
import tempfile


def atomic_write_text(path, text):
    """Write a whole file at once: temp file in the same directory, then rename.
    A reader (odr-padenc for the DLS) never sees a half-written file, and a power cut
    during the write keeps the previous version instead of an empty / cut file."""
    directory = os.path.dirname(os.path.abspath(path))
    fd, temp_path = tempfile.mkstemp(prefix=".tmp-", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        try:
            os.chmod(temp_path, 0o644)
        except OSError:
            pass
        os.replace(temp_path, path)
    except BaseException:
        try:
            os.unlink(temp_path)
        except OSError:
            pass
        raise


def read_config_file(path):
    if not os.path.isfile(path):
        return {}, [], []

    with open(path, encoding="utf-8") as handle:
        lines = handle.readlines()

    for raw_line in lines:
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("["):
            return _read_ini_config(path)
        break

    return _read_flat_config(lines)


def write_flat_config(path, settings, playlist):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    ordered_keys = [
        "Bitrate",
        "Channels",
        "ZmqOut",
        "ZmqOut2",
        "EdiIdentifier",
        "EdiFec",
        "Theme",
        "Silence",
        "SampleRate",
        "Codec",
        "Gain",
        "Volume",
        "DLSText",
        "ForceDefaultDLS",
        "DlsFromFile",
        "DLPlusOn",
        "SLSOn",
        "SLSTitleCard",
        "SLSCoverLocal",
        "SLSCoverOnline",
        "SLSDefaultLogo",
        "SlideDir",
        "SlideWait",
        "PadLen",
        "PlaylistAutostart",
        "EncoderAutostart",
        "Shuffle",
        "Repeat",
        "RepeatMode",
        "LocalMonitor",
        "WatchLoadedFolders",
        "LastLogoDir",
        "PlaylistFolderRoots",
        "PlaylistGroupStates",
        "PlaylistOverrides",
    ]

    lines = [f"{key}={settings.get(key, '')}\n" for key in ordered_keys]
    lines += [f"SLSLogo={entry}\n" for entry in settings.get("__sls_logos__", [])]
    lines += [f"PLEntry={entry}\n" for entry in playlist]
    atomic_write_text(path, "".join(lines))


def _read_flat_config(lines):
    settings = {}
    playlist = []
    sls_logos = []

    for raw_line in lines:
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        if key == "PLEntry":
            playlist.append(value)
        elif key == "SLSLogo":
            sls_logos.append(value)
        else:
            settings[key] = value

    return settings, playlist, sls_logos


def _read_ini_config(path):
    cfg = configparser.ConfigParser()
    cfg.read(path, encoding="utf-8")

    settings = {}
    playlist = []
    sls_logos = []

    if cfg.has_section("encodeur"):
        settings.update(cfg["encodeur"])
    if cfg.has_section("playlist"):
        for _, value in sorted(cfg["playlist"].items()):
            playlist.append(value)
    if cfg.has_section("slslogos"):
        for _, value in sorted(cfg["slslogos"].items()):
            sls_logos.append(value)

    key_map = {
        "bitrate": "Bitrate",
        "channels": "Channels",
        "zmqout": "ZmqOut",
        "zmqout2": "ZmqOut2",
        "ediidentifier": "EdiIdentifier",
        "edifec": "EdiFec",
        "theme": "Theme",
        "silence": "Silence",
        "samplerate": "SampleRate",
        "codec": "Codec",
        "gain": "Gain",
        "volume": "Volume",
        "dlstext": "DLSText",
        "forcedefaultdls": "ForceDefaultDLS",
        "dlsfromfile": "DlsFromFile",
        "dlpluson": "DLPlusOn",
        "slson": "SLSOn",
        "slstitlecard": "SLSTitleCard",
        "slscoverlocal": "SLSCoverLocal",
        "slscoveronline": "SLSCoverOnline",
        "slsdefaultlogo": "SLSDefaultLogo",
        "slidedir": "SlideDir",
        "slidewait": "SlideWait",
        "padlen": "PadLen",
        "playlistautostart": "PlaylistAutostart",
        "encoderautostart": "EncoderAutostart",
        "shuffle": "Shuffle",
        "repeat": "Repeat",
        "repeatmode": "RepeatMode",
        "localmonitor": "LocalMonitor",
        "watchloadedfolders": "WatchLoadedFolders",
        "lastlogodir": "LastLogoDir",
        "playlistfolderroots": "PlaylistFolderRoots",
        "playlistgroupstates": "PlaylistGroupStates",
        "playlistoverrides": "PlaylistOverrides",
    }

    normalized = {}
    for key, value in settings.items():
        normalized[key_map.get(key, key)] = value

    return normalized, playlist, sls_logos
