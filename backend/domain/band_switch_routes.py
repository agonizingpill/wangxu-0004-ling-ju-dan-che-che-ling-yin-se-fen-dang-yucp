from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from core.access import allow
from core.db import transaction
from domain import band_switches

router = APIRouter(tags=["换参考批"])
write = Depends(allow("operator", "admin"))


class SwitchRequest(BaseModel):
    production: str = Field(min_length=3, max_length=32)
    new_run_id: int = Field(gt=0)


@router.post("/band-switches", status_code=201)
def propose(body: SwitchRequest, _=write):
    with transaction() as conn:
        return band_switches.propose(conn, body.production, body.new_run_id, _["id"])


@router.post("/band-switches/{proposal_id}/activate", status_code=200)
def activate(proposal_id: int, _=write):
    with transaction() as conn:
        return band_switches.activate(conn, proposal_id)


@router.get("/band-switches/{proposal_id}")
def detail(proposal_id: int, _=Depends(allow())):
    with transaction() as conn:
        return band_switches.describe(conn, proposal_id)


@router.get("/bell-batches/{code}/band-switches")
def for_batch(code: str, _=Depends(allow())):
    with transaction() as conn:
        return band_switches.list_for_batch(conn, code)


@router.get("/bell-batches/{code}/active-grading")
def active_grading(code: str, _=Depends(allow())):
    with transaction() as conn:
        return band_switches.active_grading(conn, code)
