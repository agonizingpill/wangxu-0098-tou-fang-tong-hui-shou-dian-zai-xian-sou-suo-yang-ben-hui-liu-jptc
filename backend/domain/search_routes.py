"""Serve searches and expose their immutable exposure records."""

from fastapi import APIRouter, Depends

from core.access import allow
from core.db import transaction
from core.errors import DomainError
from domain.contracts import SearchInput
from domain.serving import search

router = APIRouter(prefix="/searches", tags=["Live search"])


@router.post("", status_code=201)
def find(data: SearchInput, user=Depends(allow("operator", "admin"))):
    with transaction() as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        return search(conn, data, user["id"])


@router.get("/{search_id}")
def exposure_log(search_id: int, _user=Depends(allow())):
    with transaction() as conn:
        header = conn.execute(
            """SELECT id,event_at,material,grid_x,grid_y,max_results,maximum_distance,
                      policy_id,route,route_reason FROM drop_searches WHERE id=%s""",
            (search_id,),
        ).fetchone()
        if header is None:
            raise DomainError(404, "未找到曝光批次")
        exposures = conn.execute(
            """SELECT e.point_code,p.name,p.district,e.revision_id,e.rank,e.distance,r.intake_score
               FROM drop_exposures e JOIN drop_points p ON p.code=e.point_code
                    JOIN drop_revisions r ON r.id=e.revision_id
               WHERE e.search_id=%s ORDER BY e.rank""",
            (search_id,),
        ).fetchall()
    return {"search": header, "exposures": exposures}
