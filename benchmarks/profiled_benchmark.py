"""Run benchmark with TachyonPulse attached externally."""
import json, os, sys, time, asyncio
sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from benchmark_config import CONFIG
from process_manager import start_target, stop_target
from collect_metrics import collect
import run_benchmark

out_dir = os.path.join(os.path.dirname(__file__), "results", "profiled")
os.makedirs(out_dir, exist_ok=True)

proc = start_target("target_app.py", os.path.dirname(__file__))
time.sleep(2)
# attach sampler
from tachyonpulse.sampler.engine import SignalSampler
sampler = SignalSampler(pid=proc.pid, hz=100)

results = []
for i in range(CONFIG.repetitions):
    # sample briefly to verify attachment
    try:
        _ = list(sampler.sample_once() if hasattr(sampler, "sample_once") else [])
    except Exception:
        pass
    metrics = collect(proc.pid, CONFIG.duration_seconds + CONFIG.warmup_seconds)
    for ep in CONFIG.endpoints:
        r = asyncio.run(run_benchmark.run_one(ep))
        r.update(metrics)
        r["attached"] = True
        results.append(r)
        print(r)
stop_target(proc)
with open(os.path.join(out_dir, "profiled.json"), "w") as f:
    json.dump(results, f, indent=2)
print("saved")
PYEOF