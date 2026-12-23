"""The fusion in a process of its own, so that a GPU crash cannot harm napari.

After some GPU errors (an illegal memory access, a kernel stopped by the
driver) CUDA refuses all further work in the process they happened in: only a
new process helps. So the fusion runs in one, and once more if it was lost.

The parent (:func:`fuse_in_own_process`) puts the arrays into a temporary
folder and starts ``python -m napari_lsft._reconstruction.own_process <folder>``
(:func:`main`), which reports its progress as JSON lines on stdout and leaves
the result in the folder.
"""

import json
import os
import pickle
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

import numpy as np
import psutil

from .fusion import GpuLost, fuse_volume, gpu_lost

#: The child's exit code for "the GPU is lost to this process".
LOST = 3


def fuse_in_own_process(callbacks, data, angles, offset, tilt, sheet_sigma, init,
                        settings, report: dict, reverse_rotation, n_workers, scale=1.0):
    """:func:`.fusion.fuse_volume` in a new process, tried twice.

    ``callbacks(again)`` gives the two progress callbacks, for the first and
    the second try.
    """
    _remove_leftovers()
    with tempfile.TemporaryDirectory(prefix=f"napari-lsft-{os.getpid()}-",
                                     ignore_cleanup_errors=True) as name:
        folder = Path(name)
        np.save(folder / "data.npy", data)
        np.save(folder / "init.npy", init)
        with open(folder / "job.pickle", "wb") as f:
            pickle.dump(dict(angles=angles, offset=offset, tilt=tilt, sheet_sigma=sheet_sigma,
                             settings=settings, reverse_rotation=reverse_rotation,
                             n_workers=n_workers, scale=scale), f)
        code, error = _run(folder, callbacks(False))
        again = _crashed(code)
        if again:
            code, error = _run(folder, callbacks(True))
        if _crashed(code):
            raise GpuLost(f"GPU fusion crashed twice ({error}). napari itself is not "
                          "affected. Try again later, or choose CPU.")
        if code != 0:
            raise RuntimeError(error)
        with open(folder / "report.pickle", "rb") as f:
            report.update(pickle.load(f))
        if again:
            report["device"] = f"{report.get('device', '')}, second try after a GPU crash"
        return np.load(folder / "result.npy")


def _remove_leftovers():
    """Folders of programs that were killed: they can hold gigabytes."""
    for folder in Path(tempfile.gettempdir()).glob("napari-lsft-*-*"):
        owner = re.match(r"napari-lsft-(\d+)-", folder.name)
        if owner and not psutil.pid_exists(int(owner[1])):
            shutil.rmtree(folder, ignore_errors=True)


def _crashed(code: int) -> bool:
    """The GPU was lost, or the process died without a word (Python's own
    exit code for an error it could not report is 1)."""
    return code not in (0, 1)


def _command(folder: Path) -> list:
    return [sys.executable, "-m", __spec__.name, str(folder)]


def _run(folder: Path, callbacks: dict):
    """Start the child and pass on its progress: ``(exit code, error)``."""
    package_parent = str(Path(__file__).resolve().parents[2])
    env = dict(os.environ, PYTHONUTF8="1", PYTHONPATH=os.pathsep.join(
        p for p in (package_parent, os.environ.get("PYTHONPATH")) if p))
    error = ""
    with open(folder / "log.txt", "w+", encoding="utf-8", errors="replace") as log:
        # Its stdin stays open as long as this process lives, see _follow_parent.
        child = subprocess.Popen(
            _command(folder), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log,
            env=env, encoding="utf-8",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        try:
            for line in child.stdout:
                message = json.loads(line)
                if "error" in message:
                    error = message["error"]
                elif callbacks.get(message["callback"]):
                    callbacks[message["callback"]](message["current"], message["total"])
            code = child.wait()
        finally:
            if child.poll() is None:
                child.kill()
                child.wait()
            child.stdin.close()
            child.stdout.close()
        if code != 0 and not error:
            log.seek(0)
            last = [line.strip() for line in log if line.strip()][-1:]
            error = last[0] if last else f"exit code {code:#x}"
    return code, error


# ---------------------------------------------------------------------------
# The child
# ---------------------------------------------------------------------------

def _follow_parent():
    """End when napari does: its end of stdin closes, however it ended."""
    def watch():
        sys.stdin.buffer.read()
        os._exit(1)
    threading.Thread(target=watch, daemon=True).start()


def main(folder: Path) -> int:
    _follow_parent()
    # Only messages on the real stdout; what libraries print goes to the log.
    out, sys.stdout = sys.stdout, sys.stderr

    def send(**message):
        print(json.dumps(message), file=out, flush=True)

    def callback(name):
        return lambda current, total: send(callback=name, current=int(current), total=int(total))

    try:
        with open(folder / "job.pickle", "rb") as f:
            job = pickle.load(f)
        report = {}
        result = fuse_volume(
            np.load(folder / "data.npy", mmap_mode="r"),
            init=np.load(folder / "init.npy", mmap_mode="c"),
            report=report, progress_callback=callback("progress_callback"),
            estimate_callback=callback("estimate_callback"), **job)
        np.save(folder / "result.npy", result)
        with open(folder / "report.pickle", "wb") as f:
            pickle.dump(report, f)
        return 0
    except Exception as e:  # noqa: BLE001 - the parent shows it
        import traceback
        traceback.print_exc()
        # The error behind "GPU fusion failed (...)" says it shorter.
        lost = isinstance(e, GpuLost) or gpu_lost(e)
        send(error=str(e.__cause__ or e) if lost else str(e))
        return LOST if lost else 1


if __name__ == "__main__":
    code = main(Path(sys.argv[1]))
    sys.stderr.flush()
    # Straight out: tidying up a broken CUDA context can hang.
    os._exit(code)
