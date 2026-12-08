"""Accept only observed labels and append auditable corrections."""

from fastapi import APIRouter, Depends

from core.access import allow
from core.db import transaction
from core.errors import DomainError
from domain.contracts import FeedbackInput

router = APIRouter(prefix="/searches/{search_id}/feedback", tags=["Exposure feedback"])


@router.post("", status_code=201)
def save_feedback(search_id: int, data: FeedbackInput, user=Depends(allow("operator", "admin"))):
    with transaction() as conn:
        exposure = conn.execute(
            """SELECT e.revision_id,s.event_at FROM drop_exposures e
                    JOIN drop_searches s ON s.id=e.search_id
               WHERE e.search_id=%s AND e.point_code=%s FOR UPDATE OF e""",
            (search_id, data.point_code),
        ).fetchone()
        if exposure is None or exposure["revision_id"] != data.revision_id:
            raise DomainError(409, "反馈须对应搜索中实际曝光的投放点和版本")
        if data.observed_at < exposure["event_at"]:
            raise DomainError(409, "反馈时间早于该曝光")
        latest = conn.execute(
            """SELECT id,observed_at FROM drop_feedback WHERE search_id=%s AND point_code=%s
               ORDER BY observed_at DESC,id DESC LIMIT 1""",
            (search_id, data.point_code),
        ).fetchone()
        if (latest["id"] if latest else None) != data.supersedes:
            raise DomainError(409, "更正须引用该曝光最新一笔反馈")
        if latest and latest["observed_at"] >= data.observed_at:
            raise DomainError(409, "更正事件时间必须晚于引用的反馈")
        return conn.execute(
            """INSERT INTO drop_feedback(search_id,point_code,revision_id,observed_at,outcome,supersedes,note,actor_id)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
               RETURNING id,search_id,point_code,revision_id,observed_at,outcome,supersedes,note""",
            (
                search_id, data.point_code, data.revision_id, data.observed_at, data.outcome.value,
                data.supersedes, data.note, user["id"],
            ),
        ).fetchone()


@router.get("")
def feedback_history(search_id: int, _user=Depends(allow())):
    with transaction() as conn:
        if not conn.execute("SELECT 1 FROM drop_searches WHERE id=%s", (search_id,)).fetchone():
            raise DomainError(404, "未找到曝光批次")
        rows = conn.execute(
            """SELECT id,point_code,revision_id,observed_at,outcome,supersedes,note
               FROM drop_feedback WHERE search_id=%s ORDER BY observed_at,id LIMIT 100""",
            (search_id,),
        ).fetchall()
    return {"feedback": rows}
