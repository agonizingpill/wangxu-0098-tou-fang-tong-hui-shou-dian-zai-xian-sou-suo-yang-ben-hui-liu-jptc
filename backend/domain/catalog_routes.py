"""Read site rules at an event instant and publish new revisions."""

from fastapi import APIRouter, Depends
from pydantic import AwareDatetime

from core.access import allow
from core.db import transaction
from domain.catalog import effective_points, publish_revision
from domain.contracts import PointRevision

router = APIRouter(prefix="/points", tags=["Drop points"])


@router.get("")
def point_rules(at: AwareDatetime, _user=Depends(allow())):
    with transaction() as conn:
        return {"points": effective_points(conn, at)}


@router.post("/{code}/revisions", status_code=201)
def add_revision(code: str, data: PointRevision, user=Depends(allow("admin"))):
    with transaction() as conn:
        return publish_revision(conn, code, data, user["id"])
