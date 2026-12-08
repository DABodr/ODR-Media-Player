import re

# DLS label length on air (ETSI EN 300 401: 128 characters at most). odr-padenc cuts longer
# texts, so DL+ tags placed after that point would point outside the label.
DLS_MAX_LEN = 128

# Track number in front of a file name / tag: "001_", "01 - ", "3. ", "07) ", "01-", "01 ".
# Never a plain number followed by a word ("50 Cent", "99 Luftballons", "3 Doors Down", "112"),
# nor "1-800-..." (one digit followed by a dash without space).
_TRACK_NUMBER_RE = re.compile(
    r"^\s*(?:"
    r"\d{1,3}\s*[._)]+"        # 001_  3.  07)
    r"|\d{1,3}\s+-+"           # 01 -  1 -
    r"|\d{2,3}-+"              # 01-
    r"|0\d{1,2}\s+"            # 01 Title (leading zero = track number)
    r")\s*"
)


def strip_track_number(value):
    return _TRACK_NUMBER_RE.sub("", (value or "").strip(), count=1)


def find_top_level(value, separator):
    """First position of separator outside (...) / [...] / {...}, or -1.

    "Martin Solveig (I want you - Laidback Luke RmX)" must not be split inside the brackets.
    """
    depth = 0
    for index, char in enumerate(value):
        if char in "([{":
            depth += 1
        elif char in ")]}":
            depth = max(0, depth - 1)
        elif depth == 0 and value.startswith(separator, index):
            return index
    return -1


def sanitize_broadcast_metadata(artist, title):
    return _sanitize_broadcast_label(artist), _sanitize_broadcast_label(title)


def _sanitize_broadcast_label(value):
    value = strip_track_number(value)
    value = re.sub(r"\s+", " ", value)
    return value.strip(" -_")


def build_dls_content(default_text, use_file_metadata, use_dl_plus, artist, title):
    artist, title = sanitize_broadcast_metadata(artist, title)
    if artist and artist.casefold() == title.casefold():
        artist = ""  # same text in both tags: "X - X" on air, send the title alone

    if not use_file_metadata or not (artist or title):
        return (default_text or "") + "\n"

    if use_dl_plus and artist and title:
        separator = " - "
        payload = f"{artist}{separator}{title}"[:DLS_MAX_LEN]
        artist_len = len(artist)
        title_start = artist_len + len(separator)
        title_len = len(title)
        tags = []
        # a name cut by the 128-character limit gets no tag (it would point past the text)
        if artist_len <= len(payload):
            # length marker = length - 1 (ETSI TS 102 980, as odr-padenc sends it)
            tags.append(f"DL_PLUS_TAG=4 0 {artist_len - 1}")
        if title_start + title_len <= len(payload):
            tags.append(f"DL_PLUS_TAG=1 {title_start} {title_len - 1}")
        if not tags:
            return payload + "\n"
        lines = [
            "##### parameters { #####",
            "DL_PLUS=1",
            "DL_PLUS_ITEM_TOGGLE=0",
            "DL_PLUS_ITEM_RUNNING=1",
            *tags,
            "##### parameters } #####",
            payload,
        ]
        return "\n".join(lines) + "\n"

    if artist and title:
        return f"{artist} - {title}\n"
    if title:
        return f"{title}\n"
    return f"{artist}\n"
