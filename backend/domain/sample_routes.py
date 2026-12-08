"""Submit a label cutoff and inspect the resulting paged sample data."""

from typing import Annotated

from fastapi import APIRouter, Depends, Query

from core.access import allow
from core.db import transaction
from domain.contracts import SampleWindow
from domain.samples import queue_window, read_samples

router = APIRouter(prefix="/sample-runs", tags=["Learning samples"])


@router.post("", status_code=202)
def build_samples(data: SampleWindow, user=Depends(allow("operator", "admin"))):
    with transaction() as conn:
        return queue_window(conn, data, user["id"])


@router.get("/{run_id}")
def view_samples(
    run_id: int, limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0, _user=Depends(allow()),
):
    with transaction() as conn:
        return read_samples(conn, run_id, limit, offset)
