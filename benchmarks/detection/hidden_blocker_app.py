# Optimization Analysis

Sampling frequency and /proc reads are the primary cost. External attachment uses no ptrace. Bottlenecks to investigate if overhead > 2%: sampling hz, stack file reads, memory allocation in sample loop.
""" filePath="/run/media/abhinav/New Volume/projects/infotact projects !/tachyonpulse/benchmarks/optimize_analysis.md">
<|end|><|start|><|start|>assistant<|channel|>analysis<|message|>Now detection app with hidden blocker.<|end|><|start|> assistants to=write<|channel|>analysis <|constrain|>xml<|message|><rfl:parameter name="content">
"""Controlled FastAPI app with a hidden blocking call."""
import time
import asyncio
from fastapi import FastAPI

app = FastAPI()


@app.get("/normal")
async def normal():
    await asyncio.sleep(0)
    return {"status": "ok"}


@app.get("/hidden-blocker")
async def hidden_blocker():
    await perform_operation()
    return {"status": "success"}


async def perform_operation():
    time.sleep(0.05)
PYEOF