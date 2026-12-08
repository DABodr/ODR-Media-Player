import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest

from encodeur_dab_app.instance import acquire_instance_lock, lock_holder_pid

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HOLD = (
    "import sys, time; sys.path.insert(0, sys.argv[1]);"
    "from encodeur_dab_app.instance import acquire_instance_lock as a;"
    "fd = a(sys.argv[2]); print('locked' if fd is not None else 'refused', flush=True);"
    "time.sleep(30 if fd is not None else 0)"
)

PROBE = (
    "import sys; sys.path.insert(0, sys.argv[1]);"
    "from encodeur_dab_app.instance import acquire_instance_lock as a;"
    "print('locked' if a(sys.argv[2]) is not None else 'refused')"
)


class InstanceLockTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.dir.name, "test.lock")

    def tearDown(self):
        self.dir.cleanup()

    def _try_in_other_process(self):
        out = subprocess.run([sys.executable, "-c", PROBE, ROOT, self.path],
                             capture_output=True, text=True, timeout=10)
        return out.stdout.strip()

    def test_second_instance_refused_then_accepted(self):
        fd = acquire_instance_lock(self.path)
        self.assertIsNotNone(fd)
        self.assertEqual(lock_holder_pid(self.path), os.getpid())
        self.assertEqual(self._try_in_other_process(), "refused")
        os.close(fd)                                   # first instance quits
        holder = subprocess.Popen([sys.executable, "-c", HOLD, ROOT, self.path],
                                  stdout=subprocess.PIPE, text=True)
        try:
            self.assertEqual(holder.stdout.readline().strip(), "locked")
        finally:
            holder.kill()
            holder.wait()

    def test_lock_released_when_process_is_killed(self):
        holder = subprocess.Popen([sys.executable, "-c", HOLD, ROOT, self.path],
                                  stdout=subprocess.PIPE, text=True)
        self.assertEqual(holder.stdout.readline().strip(), "locked")
        self.assertEqual(self._try_in_other_process(), "refused")
        os.kill(holder.pid, signal.SIGKILL)            # crash: no cleanup code runs
        holder.wait()
        deadline = time.monotonic() + 5
        while self._try_in_other_process() != "locked" and time.monotonic() < deadline:
            time.sleep(0.1)
        fd = acquire_instance_lock(self.path)
        self.assertIsNotNone(fd)
        os.close(fd)

    def test_lock_fd_not_inherited(self):
        fd = acquire_instance_lock(self.path)
        try:
            self.assertFalse(os.get_inheritable(fd))   # encoders / exec restart never keep it
        finally:
            os.close(fd)


if __name__ == "__main__":
    unittest.main()
