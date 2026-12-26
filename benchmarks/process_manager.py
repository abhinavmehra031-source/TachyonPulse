"""Manage target process lifecycle for benchmarking."""
import subprocess, time, os, sys


def start_target(script="target_app.py", cwd=None):
    cwd = cwd or os.path.dirname(__file__)
    return subprocess.Popen([sys.executable, script], cwd=cwd)


def stop_target(proc):
    try:
        proc.terminate()
        proc.wait(timeout=5)
    except Exception:
        proc.kill()
PYEOF