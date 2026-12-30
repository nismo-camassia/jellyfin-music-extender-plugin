"""Runs the analysis in a separate process, so that a crash or a hang on one file never stops the scan."""

import multiprocessing
import os
import shutil
import signal
import tempfile

from . import detect


class WorkerCrash(Exception):
    """The process died or was stopped during an analysis."""


class Analyzer:
    """One analysis process, kept from one file to the next (loading the libraries takes seconds)."""

    def __init__(self, threads, target=None):
        self._threads = threads
        self._target = target or _serve
        self._process = None
        self._pipe = None
        self._folder = None

    def analyze(self, path, with_beats, timeout):
        if self._process is None or not self._process.is_alive():
            self.close()
            self._start()
        process = self._process
        try:
            self._pipe.send((path, with_beats))
            if not self._pipe.poll(timeout):
                self.close()
                raise WorkerCrash(f"stopped after {timeout:.0f} s")
            error, result = self._pipe.recv()
        except (EOFError, OSError) as e:
            process.join(5)
            self.close()
            reason = " (killed, probably out of memory)" if process.exitcode == -signal.SIGKILL else ""
            raise WorkerCrash(f"the analysis process died, exit code {process.exitcode}{reason}") from e
        if error:
            raise detect.AnalysisError(error)
        return result

    def close(self):
        """Kills the process and its children (ffmpeg)."""
        process, self._process = self._process, None
        if process is None:
            return
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            process.kill()
        process.join()
        self._pipe.close()
        shutil.rmtree(self._folder, ignore_errors=True)

    def _start(self):
        context = multiprocessing.get_context("spawn")
        self._pipe, child = context.Pipe()
        self._folder = tempfile.mkdtemp(prefix="mx-worker-")
        self._process = context.Process(target=self._target, args=(child, self._folder, self._threads), daemon=True)
        self._process.start()
        child.close()


def _serve(pipe, folder, threads):
    os.setpgrp()
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    for name in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "NUMBA_NUM_THREADS"):
        os.environ[name] = str(threads)
    # Each process has its own copy of the numba cache: processes writing the same one crash (segmentation fault).
    tempfile.tempdir = folder
    cache = os.path.join(folder, "numba")
    if os.path.isdir(os.environ.get("MX_NUMBA_CACHE", "")):
        shutil.copytree(os.environ["MX_NUMBA_CACHE"], cache)
    os.environ["NUMBA_CACHE_DIR"] = cache

    import ctypes
    import gc
    import warnings
    warnings.filterwarnings("ignore")
    trim = getattr(ctypes.CDLL(None), "malloc_trim", None)

    while True:
        try:
            path, with_beats = pipe.recv()
        except EOFError:
            return
        try:
            answer = (None, detect.analyze(path, with_beats))
        except Exception as e:  # noqa: BLE001 - reported for this file, the process goes on
            answer = (f"{type(e).__name__}: {e}" if not isinstance(e, detect.AnalysisError) else str(e), None)
        pipe.send(answer)
        del answer
        gc.collect()
        if trim:
            trim(0)  # give the memory of the big spectrograms back to the system
