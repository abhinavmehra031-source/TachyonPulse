"""Run the FastAPI target with TachyonPulse's in-process sampler attached.

The target application file is not modified: this launcher imports it and runs
uvicorn in the same process as TachyonSampler.  Usage:

    python benchmarks/profiled_target.py <host> <port> <hz>
"""

import os
import sys
import threading

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)

import uvicorn

from target_app.app import app
from tachyonpulse.sampler.engine import TachyonSampler


def _drain_loop(sampler: TachyonSampler, stop: threading.Event) -> None:
    """Consume samples so the in-process buffer does grow without bound."""
    while not stop.wait(0.5):
        sampler.drain()


def main() -> None:
    host = sys.argv[1] if len(sys.argv) > 1 else "127.0.0.1"
    port = int(sys.argv[2]) if len(sys.argv) > 2 else 8000
    hz = int(sys.argv[3]) if len(sys.argv) > 3 else 50

    sampler = TachyonSampler(hz=hz)
    sampler.start()
    stop = threading.Event()
    drainer = threading.Thread(target=_drain_loop, args=(sampler, stop), daemon=True)
    drainer.start()
    server = uvicorn.Server(
        uvicorn.Config(app, host=host, port=port, log_level="warning")
    )
    try:
        server.run()
    finally:
        stop.set()
        drainer.join(timeout=2)
        sampler.stop()


if __name__ == "__main__":
    main()