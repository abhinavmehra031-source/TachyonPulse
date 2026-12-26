"""Run baseline (no profiler) benchmark repetitions."""
import json, os, subprocess, time, sys
sys.path.insert(0, os.path.dirname(__file__))
from benchmark_config import CONFIG
from collect_metrics import collect
import run_benchmark

out_dir = os.path.join(os.path.dirname(__file__), "results", "baseline")
os.makedirs(out_dir, exist_ok=True)

# start target
proc = subprocess.Popen([sys.executable, "target_app.py"], cwd=os.path.dirname(__file__))
time.sleep(2)
results = []
for i in range(CONFIG.repetitions):
    metrics = collect(proc.pid, CONFIG.duration_seconds + CONFIG.warmup_seconds)
    import asyncio
    for ep in CONFIG.endpoints:
        r = asyncio.run(run_benchmark.run_one(ep))
        r.update(metrics)
        results.append(r)
        print(r)
proc.terminate()
with open(os.path.join(out_dir, "baseline.json"), "w") as f:
    json.dump(results, f, indent=2)
print("saved")
PYEOF