"""Run a command with a time limit, and stop everything it started when time runs out."""
import os
import signal
import subprocess
import time
from contextlib import suppress
from pathlib import Path
from tempfile import TemporaryDirectory

GRACE_S = 5   # seconds between SIGTERM (please stop) and SIGKILL (stop now)


def run_process(cmd, cwd, timeout_s, stdin=None, shell=False):
    """Return (exit_code, stdout, stderr, timed_out). The child's whole process group is stopped on timeout (timed_out=True) and on
    Ctrl+C (re-raised). What a child that ended in time leaves running goes on: its output is a file, as a pipe would hold us for it."""
    with TemporaryDirectory() as folder, open(f"{folder}/out", "ab") as out, open(f"{folder}/err", "ab") as err:
        child = subprocess.Popen(cmd, cwd=cwd, shell=shell, start_new_session=True, encoding="utf-8", errors="replace",
                                 stdout=out, stderr=err, stdin=subprocess.DEVNULL if stdin is None else subprocess.PIPE)
        try:
            with suppress(subprocess.TimeoutExpired):
                child.communicate(stdin, timeout=max(timeout_s, 0.01))
        finally:
            _end(child, stop := child.returncode is None)
        return child.returncode, *(Path(f.name).read_text("utf-8", "replace") for f in (out, err)), stop


def _end(child, stop):
    """Give the child's group a second to end: bash does not wait for the tee of `> >(tee log)`. To `stop` it: SIGTERM, GRACE_S, SIGKILL."""
    with suppress(ProcessLookupError, PermissionError):     # the group is gone, or (macOS) only waits to be reaped
        os.killpg(child.pid, signal.SIGTERM if stop else 0)
        for _ in range(50 * (GRACE_S if stop else 1)):
            child.poll()
            os.killpg(child.pid, 0)
            time.sleep(0.02)
        os.killpg(child.pid, signal.SIGKILL if stop else 0)
    child.wait()
