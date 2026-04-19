import os
import shutil
import subprocess
from urllib.parse import urlparse

from .pulseaudio import default_sink_name


_PULSESINK_AVAILABLE = None


def build_playlist_entry(index, track):
    text = f"{index + 1}.  "
    text += playlist_label(track)
    if track.duration and track.duration != "?":
        text += f"  [{track.duration}]"
    return text


def playlist_label(track):
    source_label = str(getattr(track, "source_label", "") or "").strip()
    if source_label and is_stream_url(track.path):
        return source_label
    return now_playing_label(track)


def now_playing_label(track):
    if track.artist and track.title:
        return f"{track.artist} — {track.title}"
    if track.title:
        return track.title
    if is_pulse_monitor_source(track.path):
        return pulse_monitor_title(track.path)
    if is_pulse_source(track.path):
        return pulse_source_title(track.path)
    if is_stream_url(track.path):
        return default_stream_title(track.path)
    return os.path.basename(track.path)


def is_pulse_monitor_source(path):
    parsed = urlparse((path or "").strip())
    return parsed.scheme.lower() == "pulse-monitor"


def pulse_monitor_source_name(path):
    parsed = urlparse((path or "").strip())
    source = (parsed.netloc or "") + (parsed.path or "")
    return source.strip().strip("/")


def pulse_monitor_title(path):
    source = pulse_monitor_source_name(path)
    return source or "Desktop audio capture"


def is_pulse_source(path):
    parsed = urlparse((path or "").strip())
    return parsed.scheme.lower() == "pulse-source"


def pulse_source_name(path):
    parsed = urlparse((path or "").strip())
    source = (parsed.netloc or "") + (parsed.path or "")
    return source.strip().strip("/")


def pulse_source_title(path):
    source = pulse_source_name(path)
    return source or "Audio input"


def is_stream_url(path):
    parsed = urlparse((path or "").strip())
    return bool(parsed.scheme and parsed.scheme.lower() != "file")


def default_stream_title(url):
    parsed = urlparse((url or "").strip())
    host = (parsed.hostname or parsed.netloc or "").strip()
    path = (parsed.path or "").rstrip("/")
    name = os.path.basename(path) if path else ""
    if host and name:
        return f"{host} / {name}"
    if host:
        return host
    if name:
        return name
    return (url or "").strip() or "Online stream"


def build_pipeline(path, volume, loop_card, sample_rate=48000, local_monitor=False):
    safe_path = path.replace("\\", "\\\\").replace('"', '\\"')
    if is_pulse_monitor_source(path):
        source_name = pulse_monitor_source_name(path).replace("\\", "\\\\").replace('"', '\\"')
        source = f'pulsesrc device="{source_name}"'
    elif is_pulse_source(path):
        source_name = pulse_source_name(path).replace("\\", "\\\\").replace('"', '\\"')
        source = f'pulsesrc device="{source_name}"'
    elif is_stream_url(path):
        source = f'uridecodebin uri="{safe_path}"'
    else:
        source = f'filesrc location="{safe_path}" ! decodebin'

    pipeline = (
        f"{source} ! audioconvert ! audioresample ! "
        f'audio/x-raw,rate={sample_rate} ! '
        f'volume volume={volume:.4f} name=vol ! tee name=t '
        f't. ! queue ! alsasink device=plughw:{loop_card},0,0 '
        f't. ! queue ! level name=lvl interval=300000000 post-messages=true ! fakesink'
    )
    if local_monitor:
        # Route desktop monitoring explicitly to the real desktop sink and keep
        # the loopback/encoder branch as the timing master.
        pipeline += (
            " t. ! queue leaky=downstream max-size-buffers=0 "
            f"max-size-bytes=0 max-size-time=250000000 ! {_local_monitor_sink()}"
        )
    return pipeline


def _local_monitor_sink():
    sink_name = _default_desktop_sink_name()
    if sink_name and _pulsesink_available():
        escaped = sink_name.replace("\\", "\\\\").replace('"', '\\"')
        return (
            f'pulsesink device="{escaped}" '
            "buffer-time=400000 latency-time=100000 provide-clock=false sync=false"
        )
    return "autoaudiosink"


def _default_desktop_sink_name():
    sink_name = (default_sink_name() or "").strip()
    if not sink_name or sink_name == "odr_fileplayer_capture":
        return ""
    return sink_name


def _pulsesink_available():
    global _PULSESINK_AVAILABLE
    if _PULSESINK_AVAILABLE is not None:
        return _PULSESINK_AVAILABLE

    gst_inspect = shutil.which("gst-inspect-1.0")
    if not gst_inspect:
        _PULSESINK_AVAILABLE = False
        return _PULSESINK_AVAILABLE

    try:
        result = subprocess.run(
            [gst_inspect, "pulsesink"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=2,
            check=False,
        )
        _PULSESINK_AVAILABLE = result.returncode == 0
    except Exception:
        _PULSESINK_AVAILABLE = False
    return _PULSESINK_AVAILABLE
