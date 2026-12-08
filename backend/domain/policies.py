"""Keep a history of serving modes and return reviewed fallback sites."""

from fastapi import APIRouter, Depends

from core.access import allow
from core.db import transaction
from domain.contracts import PolicyChange

router = APIRouter(tags=["Serving policy"])


def current(conn):
    return conn.execute(
        "SELECT id,mode,rationale,changed_at FROM serving_policies ORDER BY id DESC LIMIT 1"
    ).fetchone()


def fallback_sites(conn, material):
    return [
        row["point_code"] for row in conn.execute(
            "SELECT point_code FROM fallback_rules WHERE material=%s ORDER BY position", (material,),
        )
    ]


@router.get("/serving-policy")
def policy(_user=Depends(allow())):
    with transaction() as conn:
        return {"policy": current(conn), "fallback_rules": conn.execute(
            "SELECT material,position,point_code FROM fallback_rules ORDER BY material,position"
        ).fetchall()}


@router.post("/serving-policy", status_code=201)
def switch_policy(data: PolicyChange, user=Depends(allow("admin"))):
    with transaction() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(773918)")
        return conn.execute(
            """INSERT INTO serving_policies(mode,rationale,changed_by) VALUES (%s,%s,%s)
               RETURNING id,mode,rationale,changed_at""",
            (data.mode.value, data.rationale, user["id"]),
        ).fetchone()
