"""Compare baseline vs profiled and compute overhead."""
import json, os, statistics

base = json.load(open(os.path.join(os.path.dirname(__file__), "results", "baseline", "baseline.json")))
prof = json.load(open(os.path.join(os.path.dirname(__file__), "results", "profiled", "profiled.json")))

def med_rps(data, ep):
    vals = [d["rps"] for d in data if d["endpoint"] == ep]
    return statistics.median(vals) if vals else 0

out = os.path.join(os.path.dirname(__file__), "results", "comparison")
os.makedirs(out, exist_ok=True)
report = {}
for ep in ("/sync", "/async"):
    br = med_rps(base, ep)
    pr = med_rps(prof, ep)
    overhead = ((br - pr) / br * 100) if br else 0
    report[ep] = {"baseline_rps": br, "profiled_rps": pr, "overhead_percent": overhead}
    print(ep, report[ep])
with open(os.path.join(out, "comparison.json"), "w") as f:
    json.dump(report, f, indent=2)
PYEOF