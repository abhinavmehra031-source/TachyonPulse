"""Collect CPU and memory utilization for a target process."""
import time
import psutil


def collect(pid, duration):
    proc = psutil.Process(pid)
    cpu_samples = []
    mem_samples = []
    end = time.monotonic() + duration
    # prime
    proc.cpu_percent(interval=None)
    while time.monotonic() < end:
        cpu_samples.append(proc.cpu_percent(interval=0.1))
        mem_samples.append(proc.memory_info().rss / (1024 * 1024))
    return {
        "cpu_utilization_percent": round(sum(cpu_samples) / len(cpu_samples), 2) if cpu_samples else 0.0,
        "memory_utilization_mb": round(sum(mem_samples) / len(mem_samples), 2) if mem_samples else 0.0,
    }
