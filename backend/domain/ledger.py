"""Reflow general ledger (回流总账).

The ledger is built *on top of* the existing sample-window entry
(``sample_runs`` + ``drop_samples``).  One sample batch owns exactly one
ledger cell (``ledger_cells.run_id`` is unique); the per-material detail
rows (``ledger_cell_materials``) are the same ``GROUP BY`` aggregation of
``drop_samples`` that the cell is summed from, so every material acceptance
rate reconciles with the cell detail.

Idempotency / concurrency:

* ``build_cell`` upserts the cell and its material rows inside one
  transaction, taking the sample-run row lock plus a per-run advisory lock.
  Reruns and worker retries recompute the same cell instead of adding slots.
* Window submissions carry a deterministic ``batch_key`` with a unique
  partial index; concurrent shifts serialize on the batch advisory lock and
  the unique key guarantees a single landing.
* Published monthly reports are frozen JSON snapshots and are never
  rewritten by later rebuilds, policy changes or corrections.
"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from hashlib import sha256

from psycopg.types.json import Jsonb

from core.errors import DomainError
from domain import samples

LOCAL_ZONE = timezone(timedelta(hours=8))

EMPTY_MESSAGE = "暂无可判样本"


def _json_default(value):
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    raise TypeError(f"Object of type {type(value).__name__} is not JSON serializable")


def jsonb(value) -> Jsonb:
    return Jsonb(value, dumps=lambda obj: json.dumps(obj, ensure_ascii=False, default=_json_default))

ATTR_EXPOSURE_MONTH = "exposure_month"
ATTR_CORRECTION_MONTH = "correction_month"

ATTRIBUTION_LABELS = {
    ATTR_EXPOSURE_MONTH: "月底补录的更正随曝光所在账期计入（算本月）",
    ATTR_CORRECTION_MONTH: "月底补录的更正按更正反馈发生账期计入（跨月算下月）",
}

# Accept the vocabulary a caller might use for the museum's decision.
ATTRIBUTION_ALIASES = {
    "exposure_month": ATTR_EXPOSURE_MONTH,
    "exposure": ATTR_EXPOSURE_MONTH,
    "event_month": ATTR_EXPOSURE_MONTH,
    "event": ATTR_EXPOSURE_MONTH,
    "feature_month": ATTR_EXPOSURE_MONTH,
    "current_month": ATTR_EXPOSURE_MONTH,
    "this_month": ATTR_EXPOSURE_MONTH,
    "same_month": ATTR_EXPOSURE_MONTH,
    "month_of_exposure": ATTR_EXPOSURE_MONTH,
    "本月": ATTR_EXPOSURE_MONTH,
    "当月": ATTR_EXPOSURE_MONTH,
    "算本月": ATTR_EXPOSURE_MONTH,
    "更正随曝光月": ATTR_EXPOSURE_MONTH,
    "按曝光月": ATTR_EXPOSURE_MONTH,
    "曝光月": ATTR_EXPOSURE_MONTH,
    "correction_month": ATTR_CORRECTION_MONTH,
    "correction": ATTR_CORRECTION_MONTH,
    "feedback_month": ATTR_CORRECTION_MONTH,
    "record_month": ATTR_CORRECTION_MONTH,
    "observed_month": ATTR_CORRECTION_MONTH,
    "next_month": ATTR_CORRECTION_MONTH,
    "next": ATTR_CORRECTION_MONTH,
    "following_month": ATTR_CORRECTION_MONTH,
    "下月": ATTR_CORRECTION_MONTH,
    "次月": ATTR_CORRECTION_MONTH,
    "算下月": ATTR_CORRECTION_MONTH,
    "按补录月": ATTR_CORRECTION_MONTH,
    "补录月": ATTR_CORRECTION_MONTH,
    "按更正月": ATTR_CORRECTION_MONTH,
    "更正月": ATTR_CORRECTION_MONTH,
}

MONTH_RE = r"^\d{4}-(0[1-9]|1[0-2])$"

# Wall-clock month (UTC+8) of a timestamptz column, independent of the
# server timezone database/session setting: shift the epoch by +8h and
# format the resulting UTC timestamp.
def _period_expr(column: str) -> str:
    return (
        "to_char(to_timestamp(EXTRACT(EPOCH FROM "
        f"{column}) + 8 * 3600) AT TIME ZONE 'UTC', 'YYYY-MM')"
    )


def period_of(value) -> str:
    return value.astimezone(LOCAL_ZONE).strftime("%Y-%m")


def normalize_period(value: str) -> str:
    text = str(value or "").strip()
    if len(text) >= 7 and text[:4].isdigit() and text[4:5] == "-":
        head = text[:7]
        if len(head) == 7 and head[5:7].isdigit() and 1 <= int(head[5:7]) <= 12:
            return head
    if len(text) == 9 and text[4] == "年" and text.endswith("月"):
        year, month = text[:4], text[5:-1]
        if year.isdigit() and month.isdigit() and 1 <= int(month) <= 12:
            return f"{year}-{int(month):02d}"
    raise DomainError(422, "账期格式须为 YYYY-MM（如 2026-12）")


def normalize_attribution(value: str) -> str:
    key = str(value or "").strip().lower().replace(" ", "_")
    mapped = ATTRIBUTION_ALIASES.get(key) or ATTRIBUTION_ALIASES.get(str(value or "").strip())
    if mapped is None:
        raise DomainError(
            422,
            "更正归属口径须为 exposure_month（算本月）或 correction_month（算下月）",
        )
    return mapped


def deterministic_batch_key(starts_at, ends_at, label_cutoff, client_key: str | None) -> str:
    if client_key:
        return "cli:" + client_key.strip()
    raw = "|".join(
        dt.astimezone(timezone.utc).isoformat()
        for dt in (starts_at, ends_at, label_cutoff)
    )
    return "win:" + sha256(raw.encode()).hexdigest()[:32]


def rate_pair(accepted: int, total: int) -> dict:
    ratio = round(accepted / total, 4) if total else 0.0
    return {
        "acceptance_rate": ratio,
        "acceptance_rate_pct": round(ratio * 100, 2),
        "rate": ratio,
    }


def material_payload(material: str, total: int, accepted: int, declined: int) -> dict:
    return {
        "material": material,
        "total_count": total,
        "accepted_count": accepted,
        "declined_count": declined,
        **rate_pair(accepted, total),
    }


def serialize_cell(row) -> dict:
    cell = dict(row)
    cell.update(rate_pair(cell["accepted_count"], cell["total_count"]))
    cell["message"] = EMPTY_MESSAGE if cell["status"] == "no_judgeable" else None
    return cell


def get_settings(conn) -> dict:
    row = conn.execute(
        "SELECT id, correction_attribution, updated_by, updated_at "
        "FROM ledger_settings WHERE id = 1"
    ).fetchone()
    if row is None:
        conn.execute("INSERT INTO ledger_settings(id) VALUES (1) ON CONFLICT (id) DO NOTHING")
        row = conn.execute(
            "SELECT id, correction_attribution, updated_by, updated_at "
            "FROM ledger_settings WHERE id = 1"
        ).fetchone()
    return dict(row)


def set_attribution(conn, value: str, actor: int | None) -> dict:
    attribution = normalize_attribution(value)
    conn.execute(
        "UPDATE ledger_settings SET correction_attribution=%s, updated_by=%s, updated_at=now() "
        "WHERE id=1",
        (attribution, actor),
    )
    settings = get_settings(conn)
    settings["decision"] = ATTRIBUTION_LABELS[attribution]
    return settings


def search_cell(conn, cell_id: int, *, lock: bool = False):
    query = "SELECT * FROM ledger_cells WHERE id=%s"
    row = conn.execute(query + (" FOR UPDATE" if lock else ""), (cell_id,)).fetchone()
    if row is None:
        raise DomainError(404, "未找到总账格位")
    return row


def list_material_rows(conn, cell_id: int) -> list[dict]:
    rows = conn.execute(
        "SELECT material,total_count,accepted_count,declined_count,acceptance_rate "
        "FROM ledger_cell_materials WHERE cell_id=%s ORDER BY material",
        (cell_id,),
    ).fetchall()
    return [
        {
            "material": row["material"],
            "total_count": row["total_count"],
            "accepted_count": row["accepted_count"],
            "declined_count": row["declined_count"],
            "acceptance_rate": round(float(row["acceptance_rate"]), 4),
            "acceptance_rate_pct": round(float(row["acceptance_rate"]) * 100, 2),
        }
        for row in rows
    ]


# One set-based aggregation over the sample-window output.  The stored
# ledger_cell_materials rows are written from exactly this result.
CELL_MATERIAL_SQL = """
    SELECT d.material AS material,
           count(*) AS total_count,
           count(*) FILTER (WHERE d.outcome = 'accepted') AS accepted_count,
           count(*) FILTER (WHERE d.outcome = 'declined') AS declined_count
    FROM drop_samples d
    WHERE d.run_id = %s AND d.material IS NOT NULL
    GROUP BY d.material
    ORDER BY d.material
"""


def build_cell(conn, run_id: int, actor: int | None = None) -> dict:
    """Create or refresh the single ledger cell for a sample run.

    Safe to call repeatedly (rerun) and under concurrency: the run row lock
    plus per-run advisory lock serialize callers, and all writes are
    idempotent upserts.  An interrupted attempt rolls back atomically; the
    next attempt still lands one cell.
    """
    run = samples.search_run(conn, run_id, lock=True)
    if run["state"] != "ready":
        raise DomainError(409, "样本窗口尚未生成完成，暂不能并入总账")

    conn.execute(
        "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
        (f"ledger-run:{run_id}",),
    )

    existing = conn.execute(
        "SELECT id FROM ledger_cells WHERE run_id=%s", (run_id,)
    ).fetchone()
    created = existing is None
    period = period_of(run["starts_at"])

    if existing is None:
        cell_id = conn.execute(
            """INSERT INTO ledger_cells(run_id,batch_key,period,status,source_sample_count,created_by)
               VALUES (%s,%s,%s,'building',%s,%s) RETURNING id""",
            (run_id, run.get("batch_key"), period, run["sample_count"], actor),
        ).fetchone()["id"]
    else:
        # Refresh in place: do not reset to 'building' (the table checks tie
        # building to zero counts / null built_at).  The row lock and the
        # advisory lock keep the recomputation private until the final update
        # commits atomically.
        cell_id = existing["id"]

    agg = conn.execute(CELL_MATERIAL_SQL, (run_id,)).fetchall()
    materials = [
        material_payload(
            row["material"], row["total_count"], row["accepted_count"], row["declined_count"]
        )
        for row in agg
    ]
    total = sum(item["total_count"] for item in materials)
    accepted = sum(item["accepted_count"] for item in materials)
    declined = sum(item["declined_count"] for item in materials)
    status = "ready" if total > 0 else "no_judgeable"

    for item in materials:
        conn.execute(
            """INSERT INTO ledger_cell_materials
                   (cell_id,material,total_count,accepted_count,declined_count,acceptance_rate)
               VALUES (%s,%s,%s,%s,%s,%s)
               ON CONFLICT (cell_id,material) DO UPDATE SET
                   total_count=EXCLUDED.total_count,
                   accepted_count=EXCLUDED.accepted_count,
                   declined_count=EXCLUDED.declined_count,
                   acceptance_rate=EXCLUDED.acceptance_rate""",
            (
                cell_id, item["material"], item["total_count"], item["accepted_count"],
                item["declined_count"], item["acceptance_rate"],
            ),
        )
    # Immutable runs never lose a material, but keep the detail table exactly
    # matching the aggregation on every refresh.
    conn.execute(
        "DELETE FROM ledger_cell_materials WHERE cell_id=%s "
        "AND material <> ALL(%s::text[])",
        (cell_id, [item["material"] for item in materials]),
    )

    conn.execute(
        """UPDATE ledger_cells
              SET status=%s, total_count=%s, accepted_count=%s, declined_count=%s,
                  source_sample_count=%s, checkpoint_seq=1, built_at=now(),
                  period=%s, batch_key=COALESCE(%s, batch_key), updated_at=now()
            WHERE id=%s""",
        (
            status, total, accepted, declined, run["sample_count"], period,
            run.get("batch_key"), cell_id,
        ),
    )

    cell = serialize_cell(search_cell(conn, cell_id))
    return {
        "cell": cell,
        "materials": list_material_rows(conn, cell_id),
        "message": None if status == "ready" else EMPTY_MESSAGE,
        "created": created,
    }


def build_cell_job(conn, payload: dict) -> dict:
    """Worker entry point for the ``build_ledger_cell`` queue kind."""
    run_id = int(payload["run"])
    result = build_cell(conn, run_id)
    return {
        "run_id": run_id,
        "cell_id": result["cell"]["id"],
        "status": result["cell"]["status"],
        "total_count": result["cell"]["total_count"],
        "message": result["message"],
    }


def merge_window(
    conn, *, starts_at, ends_at, label_cutoff, idempotency_key: str | None, actor: int | None
) -> dict:
    """Submit a window through the existing sample pipeline and land its cell.

    The deterministic batch key makes two simultaneous identical submissions
    collapse to one sample run and one ledger cell.
    """
    batch_key = deterministic_batch_key(starts_at, ends_at, label_cutoff, idempotency_key)
    conn.execute(
        "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
        (f"ledger-batch:{batch_key}",),
    )

    run = conn.execute(
        "SELECT * FROM sample_runs WHERE batch_key=%s FOR UPDATE", (batch_key,)
    ).fetchone()
    reused_batch = run is not None
    if run is None:
        run = conn.execute(
            """INSERT INTO sample_runs(starts_at,ends_at,label_cutoff,created_by,batch_key)
               VALUES (%s,%s,%s,%s,%s) RETURNING *""",
            (starts_at, ends_at, label_cutoff, actor, batch_key),
        ).fetchone()

    if run["state"] == "queued":
        # Same materialization SQL as POST /sample-runs -> worker.
        samples.populate(conn, run["id"])
        run = samples.search_run(conn, run["id"])

    result = build_cell(conn, run["id"], actor)
    result["batch_key"] = batch_key
    result["reused_batch"] = reused_batch
    result["run"] = dict(run)
    return result


def ingest_pending(conn, actor: int | None = None, *, limit: int = 100, run_ids=None) -> dict:
    """Nightly merge: admit ready sample runs that do not own a cell yet.

    Re-running the merge never creates new slots; runs already owning a cell
    are skipped unless explicitly listed in ``run_ids`` (then the cell is
    refreshed in place).
    """
    if run_ids:
        runs = conn.execute(
            "SELECT id,state FROM sample_runs WHERE id = ANY(%s) ORDER BY id",
            (list(run_ids),),
        ).fetchall()
    else:
        runs = conn.execute(
            """SELECT r.id, r.state FROM sample_runs r
               WHERE r.state = 'ready'
                 AND NOT EXISTS (SELECT 1 FROM ledger_cells c WHERE c.run_id = r.id)
               ORDER BY r.id LIMIT %s""",
            (limit,),
        ).fetchall()

    cells = []
    skipped = []
    for run in runs:
        if run["state"] != "ready":
            skipped.append({"run_id": run["id"], "state": run["state"]})
            continue
        result = build_cell(conn, run["id"], actor)
        cells.append(
            {
                "cell_id": result["cell"]["id"],
                "run_id": result["cell"]["run_id"],
                "status": result["cell"]["status"],
                "total_count": result["cell"]["total_count"],
                "created": result["created"],
                "message": result["message"],
            }
        )
    return {"processed": len(cells), "cells": cells, "skipped": skipped}


def nightly_merge_job(conn, payload: dict) -> dict:
    return ingest_pending(conn, None, limit=int(payload.get("limit", 100)))


def list_cells(conn, *, limit: int, offset: int, period: str | None = None,
              status: str | None = None) -> dict:
    where = []
    params: list = []
    if period:
        where.append("period = %s")
        params.append(normalize_period(period))
    if status:
        if status not in ("building", "ready", "no_judgeable"):
            raise DomainError(422, "格位状态须为 building、ready 或 no_judgeable")
        where.append("status = %s")
        params.append(status)
    clause = ("WHERE " + " AND ".join(where)) if where else ""
    total = conn.execute(
        f"SELECT count(*) AS total FROM ledger_cells {clause}", params
    ).fetchone()["total"]
    rows = conn.execute(
        f"SELECT * FROM ledger_cells {clause} ORDER BY id DESC LIMIT %s OFFSET %s",
        [*params, limit, offset],
    ).fetchall()
    return {"cells": [serialize_cell(row) for row in rows], "total": total,
            "limit": limit, "offset": offset}


def cell_detail(conn, cell_id: int) -> dict:
    cell = serialize_cell(search_cell(conn, cell_id))
    materials = list_material_rows(conn, cell_id)
    return {
        "cell": cell,
        "materials": materials,
        "message": EMPTY_MESSAGE if cell["status"] == "no_judgeable" else None,
    }


def overview(conn) -> dict:
    settings = get_settings(conn)
    stats = conn.execute(
        """SELECT count(*) AS cells,
                  count(*) FILTER (WHERE status='ready') AS ready_cells,
                  count(*) FILTER (WHERE status='no_judgeable') AS empty_cells,
                  coalesce(sum(total_count), 0) AS total_count,
                  coalesce(sum(accepted_count), 0) AS accepted_count,
                  coalesce(sum(declined_count), 0) AS declined_count
             FROM ledger_cells"""
    ).fetchone()
    mat_rows = conn.execute(
        """SELECT material,
                  sum(total_count) AS total_count,
                  sum(accepted_count) AS accepted_count,
                  sum(declined_count) AS declined_count
             FROM ledger_cell_materials GROUP BY material ORDER BY material"""
    ).fetchall()
    materials = [
        material_payload(
            row["material"], row["total_count"], row["accepted_count"], row["declined_count"]
        )
        for row in mat_rows
    ]
    totals = {
        "cells": stats["cells"],
        "ready_cells": stats["ready_cells"],
        "no_judgeable_cells": stats["empty_cells"],
        "total_count": stats["total_count"],
        "accepted_count": stats["accepted_count"],
        "declined_count": stats["declined_count"],
        **rate_pair(stats["accepted_count"], stats["total_count"]),
    }
    return {
        "ledger": "reflow",
        "policy": {
            "correction_attribution": settings["correction_attribution"],
            "decision": ATTRIBUTION_LABELS[settings["correction_attribution"]],
            "updated_at": settings["updated_at"],
        },
        "totals": totals,
        "materials": materials,
        "message": EMPTY_MESSAGE if stats["cells"] > 0 and stats["total_count"] == 0 else None,
    }


def _report_material_agg(conn, period: str, attribution: str):
    label_column = "d.label_time" if attribution == ATTR_CORRECTION_MONTH else "d.feature_time"
    period_expr = _period_expr(label_column)
    rows = conn.execute(
        f"""SELECT d.material AS material,
                   count(*) AS total_count,
                   count(*) FILTER (WHERE d.outcome = 'accepted') AS accepted_count,
                   count(*) FILTER (WHERE d.outcome = 'declined') AS declined_count
              FROM drop_samples d
              JOIN ledger_cells c ON c.run_id = d.run_id
             WHERE {period_expr} = %s AND d.material IS NOT NULL
             GROUP BY d.material ORDER BY d.material""",
        (period,),
    ).fetchall()
    return [
        material_payload(
            row["material"], row["total_count"], row["accepted_count"], row["declined_count"]
        )
        for row in rows
    ], _period_expr(
        "d.label_time" if attribution == ATTR_CORRECTION_MONTH else "d.feature_time"
    )


def publish_monthly_report(conn, period_raw: str, actor: int | None) -> dict:
    period = normalize_period(period_raw)
    conn.execute(
        "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
        (f"ledger-period:{period}",),
    )

    existing = conn.execute(
        "SELECT * FROM ledger_monthly_reports WHERE period=%s", (period,)
    ).fetchone()
    if existing is not None:
        return report_response(existing, reused=True)

    settings = get_settings(conn)
    attribution = settings["correction_attribution"]
    materials, attribution_expr = _report_material_agg(conn, period, attribution)
    total = sum(item["total_count"] for item in materials)
    accepted = sum(item["accepted_count"] for item in materials)
    declined = sum(item["declined_count"] for item in materials)

    cell_rows = conn.execute(
        f"""SELECT c.id AS cell_id, c.run_id, c.period AS cell_period, c.status,
                   c.total_count, c.accepted_count, c.declined_count,
                   r.starts_at, r.ends_at, r.label_cutoff
              FROM ledger_cells c
              JOIN sample_runs r ON r.id = c.run_id
             WHERE EXISTS (
                       SELECT 1 FROM drop_samples d
                        WHERE d.run_id = c.run_id
                          AND {attribution_expr} = %s
                   )
             ORDER BY c.id""",
        (period,),
    ).fetchall()
    cells = []
    for row in cell_rows:
        cells.append(
            {
                "cell_id": row["cell_id"],
                "run_id": row["run_id"],
                "period": row["cell_period"],
                "status": row["status"],
                "total_count": row["total_count"],
                "accepted_count": row["accepted_count"],
                "declined_count": row["declined_count"],
                **rate_pair(row["accepted_count"], row["total_count"]),
                "message": EMPTY_MESSAGE if row["status"] == "no_judgeable" else None,
                "window": {
                    "starts_at": row["starts_at"].isoformat() if row["starts_at"] else None,
                    "ends_at": row["ends_at"].isoformat() if row["ends_at"] else None,
                    "label_cutoff": row["label_cutoff"].isoformat() if row["label_cutoff"] else None,
                },
            }
        )
    cell_ids = [row["cell_id"] for row in cell_rows]

    snapshot = {
        "period": period,
        "title": f"{period} 回流总账月报",
        "correction_attribution": attribution,
        "correction_attribution_label": ATTRIBUTION_LABELS[attribution],
        "attribution_basis": (
            "correction_feedback_observed_month"
            if attribution == ATTR_CORRECTION_MONTH
            else "exposure_event_month"
        ),
        "message": EMPTY_MESSAGE if total == 0 else None,
        "totals": {
            "total_count": total,
            "accepted_count": accepted,
            "declined_count": declined,
            **rate_pair(accepted, total),
        },
        "materials": materials,
        "cells": cells,
        "cell_ids": cell_ids,
    }

    row = conn.execute(
        """INSERT INTO ledger_monthly_reports
               (period,correction_attribution,snapshot,cell_ids,published_by)
           VALUES (%s,%s,%s,%s,%s) RETURNING *""",
        (period, attribution, jsonb(snapshot), cell_ids, actor),
    ).fetchone()
    return report_response(row, reused=False)


def report_response(row, *, reused: bool) -> dict:
    snapshot = row["snapshot"]
    if not isinstance(snapshot, dict):
        snapshot = json.loads(snapshot)
    return {
        **snapshot,
        "period": row["period"],
        "status": row["status"],
        "correction_attribution": row["correction_attribution"],
        "published_at": row["published_at"],
        "published_by": row["published_by"],
        "reused": reused,
        "immutable": True,
        "report": snapshot,
        "snapshot": snapshot,
    }


def get_monthly_report(conn, period_raw: str) -> dict:
    period = normalize_period(period_raw)
    row = conn.execute(
        "SELECT * FROM ledger_monthly_reports WHERE period=%s", (period,)
    ).fetchone()
    if row is None:
        raise DomainError(404, f"未找到 {period} 已发布月报")
    return report_response(row, reused=False)


def list_monthly_reports(conn) -> dict:
    rows = conn.execute(
        """SELECT period, correction_attribution, status, published_by, published_at,
                  snapshot->'totals' AS totals, snapshot->'message' AS message
             FROM ledger_monthly_reports ORDER BY period DESC"""
    ).fetchall()
    return {"reports": [dict(row) for row in rows]}
