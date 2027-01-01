"""Controlled FastAPI app with a hidden blocking call.

The /hidden-blocker route intentionally performs synchronous work in an async
handler without awaiting it.  The target file is never modified by the profiler.
"""
import asyncio
import time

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