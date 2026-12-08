"""Single running instance.

Every instance uses the same runtime files (DLS file, slide folder, PAD sockets in /tmp, ALSA
loopback): a second one overwrote the DLS on air, emptied the slides and deleted the PAD
sockets of the first. The lock is a flock() on LOCK_FILE: released by the kernel when the
process ends (crash included) and not inherited by the encoders (Python fds are not
inheritable) nor kept across the exec of the update restart.
"""

import fcntl
import os

from .constants import PAD_ID

LOCK_FILE = f"/tmp/{PAD_ID}.lock"


def acquire_instance_lock(path=LOCK_FILE):
    """Returns the open lock fd (keep it for the process life), or None when another
    instance holds the lock."""
    try:
        fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o644)
        writable = True
    except PermissionError:
        # lock file left by another user: flock on a read-only fd still works
        fd = os.open(path, os.O_RDONLY)
        writable = False
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(fd)
        return None
    if writable:
        os.ftruncate(fd, 0)
        os.write(fd, f"{os.getpid()}\n".encode())
    return fd


def lock_holder_pid(path=LOCK_FILE):
    try:
        with open(path, encoding="utf-8") as handle:
            return int(handle.read().strip() or 0)
    except (OSError, ValueError):
        return 0
