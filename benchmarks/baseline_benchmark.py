"""Run baseline (no profiler) benchmark repetitions."""
import asyncio, csv, json, os, subprocess, sys, time
sys.path.insert(0, os.path.dirname(__file__))
from benchmark_config import CONFIG
from collect_metrics import collect
import run_benchmark

ROOT = os.path.dirname(os.path.dirname(__file__))
out_dir = os.path.join(os.path.dirname(__file__), "results", "baseline")
os.makedirs(out_dir, exist_ok=True)

proc = subprocess.Popen(
    [sys.executable, "-m", "uvicorn", "target_app.app:app", "--host", CONFIG.host, "--port", str(CONFIG.port)],
    cwd=ROOT,
    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
)
time.sleep(3)

results = []
for i in range(CONFIG.repetitions):
    metrics = collect(proc.pid, CONFIG.warmup_seconds)
    for ep in CONFIG.endpoints:
        r = asyncio.run(run_benchmark.run_one(ep))
        r.update(metrics)
        r["run"] = i + 1
        r["attached"] = False
        results.append(r)
        print(r)
        with open(os.path.join(out_dir, f"baseline_run_{i+1}_{ep.strip('/')}.json"), "w") as f:
            json.dump(r, f, indent=2)

proc.terminate()
proc.wait(timeout=5)

with open(os.path.join(out_dir, "baseline.json"), "w") as f:
    json.dump(results, f, indent=2)

with open(os.path.join(out_dir, "baseline.csv"), "w", newline="") as f:
    w = csv.DictWriter(f, fieldnames=list(results[0].keys()))
    w.writeheader()
    w.writerows(results)
print("saved")
