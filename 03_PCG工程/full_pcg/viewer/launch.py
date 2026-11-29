"""Start or reopen the course's local live Viewer."""

import argparse
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
from time import monotonic, sleep
from urllib.request import urlopen
import webbrowser

from full_pcg.common import ROOT, read, write


@contextmanager
def launch_lock(path):
    with path.open("a+b") as lock:
        if os.name == "nt":
            import msvcrt

            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl

            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        yield


def healthy(url):
    try:
        with urlopen(url + "_stcore/health", timeout=1) as response:
            return response.read() == b"ok"
    except OSError:
        return False


def is_running(saved):
    pid = saved.get("pid")
    if type(pid) is not int or pid <= 0 or saved.get("project") != str(ROOT):
        return False
    if os.name == "nt":
        started = windows_process_stamp(pid)
        return started is not None and saved.get("started", started) == started
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def windows_process_stamp(pid):
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32")
    kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.GetProcessTimes.argtypes = (wintypes.HANDLE, *([ctypes.POINTER(wintypes.FILETIME)] * 4))
    kernel.GetProcessTimes.restype = wintypes.BOOL
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    handle = kernel.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return None
    try:
        created, exited, system, user = (wintypes.FILETIME() for _ in range(4))
        if kernel.GetProcessTimes(handle, created, exited, system, user) and not (
            exited.dwHighDateTime or exited.dwLowDateTime
        ):
            return (created.dwHighDateTime << 32) + created.dwLowDateTime
        return None
    finally:
        kernel.CloseHandle(handle)


def launch(port, run=None, open_browser=True):
    output = ROOT.parent / "04_PCG实验输出"
    runs = output / "runs"
    if not runs.is_dir():
        raise ValueError(f"Archive directory missing: {runs}")
    if run is not None and (not re.fullmatch(r"[a-zA-Z0-9_-]+", run) or
                            not (runs / run / "registration.json").is_file()):
        raise ValueError(f"No registered run: {run}")
    state = output / "diagnostics" / "viewer_service" / f"port_{port}"
    state.mkdir(parents=True, exist_ok=True)
    marker = state / "process.json"
    url = f"http://127.0.0.1:{port}/"
    with launch_lock(state / "launch.lock"):
        try:
            saved = read(marker) if marker.is_file() else {}
        except (OSError, json.JSONDecodeError):
            saved = {}
        if not is_running(saved):
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=.5):
                    raise ValueError(f"Viewer port {port} is already in use.")
            except OSError:
                pass
            command = [sys.executable, "-B", "-m", "streamlit", "run", "full_pcg/viewer/app.py",
                       "--server.address", "127.0.0.1", "--server.port", str(port), "--server.headless", "true",
                       "--server.runOnSave", "true", "--browser.gatherUsageStats", "false", "--theme.base", "light",
                       "--", "--runs", str(runs)]
            godot = Path("D:/steam/steamapps/common/Godot Engine/godot.windows.opt.tools.64.exe")
            if godot.is_file():
                command += ["--godot", str(godot)]
            options = ({"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else
                       {"start_new_session": True})
            with (state / "stdout.log").open("wb") as stdout, (state / "stderr.log").open("wb") as stderr:
                process = subprocess.Popen(command, cwd=ROOT, stdin=subprocess.DEVNULL, stdout=stdout, stderr=stderr,
                                           env=os.environ | {"PYTHONPATH":str(ROOT)}, **options)
            saved = {"pid":process.pid,"project":str(ROOT)}
            if os.name == "nt" and (created := windows_process_stamp(process.pid)) is not None:
                saved["started"] = created
            write(marker, saved)
        deadline = monotonic() + 15
        while not healthy(url):
            if monotonic() >= deadline or not is_running(saved):
                raise ValueError(f"Viewer did not start. See {state / 'stderr.log'}")
            sleep(.25)
    if run:
        url += f"?run={run}"
    print(url, flush=True)
    if open_browser:
        webbrowser.open(url)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", "-Port", type=int, default=8503)
    parser.add_argument("--run", "-Run")
    parser.add_argument("--no-browser", "-NoBrowser", action="store_true")
    args = parser.parse_args()
    if not 1024 <= args.port <= 65535:
        parser.error("port must be between 1024 and 65535")
    try:
        launch(args.port, args.run, not args.no_browser)
    except (OSError, ValueError) as exc:
        parser.exit(1, f"Viewer: {exc}\n")
