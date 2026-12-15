"""Demo admin API: fault injection, scenarios and data reset. Disable with SBA_ADMIN_ENABLED=false."""
from __future__ import annotations

import os

import httpx
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from . import faults
from .scenarios import BY_ID, SCENARIOS

router = APIRouter(prefix="/admin", tags=["admin"])


def _guard():
    if os.getenv("SBA_ADMIN_ENABLED", "true").lower() == "false":
        raise HTTPException(404)


@router.get("/faults")
async def get_faults():
    _guard()
    return faults.snapshot()


class FaultUpdate(BaseModel):
    agent: dict = {}
    core: dict = {}
    fraud: dict = {}


@router.post("/faults")
async def set_faults(body: FaultUpdate):
    _guard()
    unknown = (set(body.agent) - set(faults.AGENT_DEFAULTS)) | (set(body.core) - set(faults.CORE_DEFAULTS)) | (set(body.fraud) - set(faults.FRAUD_DEFAULTS))
    if unknown:
        raise HTTPException(422, f"unknown fault keys: {sorted(unknown)}")
    return await _apply(agent_f=body.agent, core_f=body.core, fraud_f=body.fraud, scenario="custom")


@router.post("/faults/clear")
async def clear_faults():
    _guard()
    return await _apply(scenario=None)


@router.get("/scenarios")
async def list_scenarios():
    _guard()
    return {"active": faults.active_scenario, "scenarios": SCENARIOS}


@router.post("/scenarios/{scenario_id}/activate")
async def activate(scenario_id: str):
    _guard()
    s = BY_ID.get(scenario_id)
    if not s:
        raise HTTPException(404, "unknown scenario")
    return await _apply(agent_f=s.get("agent"), core_f=s.get("core"), fraud_f=s.get("fraud"), scenario=scenario_id)


@router.post("/reset-demo")
async def reset_demo(keep_faults: bool = False):
    """Reset demo data in core-banking and fraud-check. Clears faults unless keep_faults=true."""
    _guard()
    saved = faults.snapshot()
    snap = await _apply(scenario=None)
    async with httpx.AsyncClient(timeout=10) as c:
        for url in (f"{faults.CORE_URL}/admin/reset", f"{faults.FRAUD_URL}/admin/reset"):
            r = await c.post(url)
            r.raise_for_status()
    if keep_faults and saved["scenario"] is not None:
        snap = await _apply(agent_f=saved["agent"], core_f=saved["core"], fraud_f=saved["fraud"], scenario=saved["scenario"])
    return {"status": "reset", "faults": snap}


async def _apply(**kw):
    try:
        return await faults.apply(**kw)
    except httpx.HTTPError as e:
        raise HTTPException(502, f"could not reach a downstream service: {e}")
