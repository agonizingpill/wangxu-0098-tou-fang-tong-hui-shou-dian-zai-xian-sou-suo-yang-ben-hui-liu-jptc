"""HTTP entry points for the reflow general ledger."""

from typing import Annotated

from fastapi import APIRouter, Body, Depends, Query, Response

from core.access import allow
from core.db import transaction
from core.jobs import enqueue
from domain import ledger
from domain.contracts import (
    LedgerIngestRequest,
    LedgerPolicyRequest,
    LedgerSubmitRequest,
    MonthlyReportRequest,
)

router = APIRouter(prefix="/ledger", tags=["Reflow ledger"])


def _policy_value(data: LedgerPolicyRequest) -> str:
    candidates = [
        data.correction_attribution, data.mode, data.policy,
        data.month_policy, data.rule, data.value,
    ]
    extra = getattr(data, "__pydantic_extra__", None) or {}
    candidates.extend(value for value in extra.values() if isinstance(value, str))
    for candidate in candidates:
        if candidate and str(candidate).strip():
            return str(candidate).strip()
    from core.errors import DomainError

    raise DomainError(422, "请提供更正归属口径 correction_attribution：exposure_month 或 correction_month")


def _period_value(data: MonthlyReportRequest) -> str:
    candidates = [data.period, data.month, data.yyyy_mm]
    extra = getattr(data, "__pydantic_extra__", None) or {}
    candidates.extend(value for value in extra.values() if isinstance(value, str))
    for candidate in candidates:
        if candidate and str(candidate).strip():
            return str(candidate).strip()
    from core.errors import DomainError

    raise DomainError(422, "请提供账期 period（YYYY-MM，如 2026-12）")


@router.get("")
def ledger_overview(_user=Depends(allow())):
    with transaction() as conn:
        return ledger.overview(conn)


@router.get("/summary")
def ledger_summary(_user=Depends(allow())):
    with transaction() as conn:
        return ledger.overview(conn)


@router.get("/policy")
def read_policy(_user=Depends(allow())):
    with transaction() as conn:
        settings = ledger.get_settings(conn)
        settings["decision"] = ledger.ATTRIBUTION_LABELS[settings["correction_attribution"]]
        return {"policy": settings}


@router.put("/policy")
def update_policy(body: LedgerPolicyRequest, user=Depends(allow("admin"))):
    value = _policy_value(body)
    with transaction() as conn:
        return {"policy": ledger.set_attribution(conn, value, user["id"])}


@router.post("/policy", status_code=201)
def create_policy(body: LedgerPolicyRequest, user=Depends(allow("admin"))):
    value = _policy_value(body)
    with transaction() as conn:
        return {"policy": ledger.set_attribution(conn, value, user["id"])}


def _submit(data: LedgerSubmitRequest, user: dict, response: Response) -> dict:
    with transaction() as conn:
        if data.run_id is not None:
            result = ledger.build_cell(conn, data.run_id, user["id"])
            job = enqueue(conn, "build_ledger_cell", {"run": data.run_id})
            result["job"] = dict(job)
            response.status_code = 201 if result["created"] else 200
            return result
        result = ledger.merge_window(
            conn,
            starts_at=data.starts_at,
            ends_at=data.ends_at,
            label_cutoff=data.label_cutoff,
            idempotency_key=data.idempotency_key,
            actor=user["id"],
        )
        response.status_code = 201 if not result["reused_batch"] else 200
        return result


@router.post("", status_code=201)
def submit_ledger(
    data: LedgerSubmitRequest, response: Response,
    user=Depends(allow("operator", "admin")),
):
    return _submit(data, user, response)


@router.post("/cells", status_code=201)
def submit_cell(
    data: LedgerSubmitRequest, response: Response,
    user=Depends(allow("operator", "admin")),
):
    return _submit(data, user, response)


@router.post("/merge", status_code=201)
def merge_window_route(
    data: LedgerSubmitRequest, response: Response,
    user=Depends(allow("operator", "admin")),
):
    """Submit a window through the sample entry and land its ledger cell."""
    return _submit(data, user, response)


@router.get("/cells")
def list_cells(
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
    period: str | None = None,
    status: str | None = None,
    _user=Depends(allow()),
):
    with transaction() as conn:
        return ledger.list_cells(
            conn, limit=limit, offset=offset, period=period, status=status
        )


@router.get("/grid")
def ledger_grid(
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
    period: str | None = None,
    status: str | None = None,
    _user=Depends(allow()),
):
    with transaction() as conn:
        return ledger.list_cells(
            conn, limit=limit, offset=offset, period=period, status=status
        )


@router.post("/ingest")
def ingest_nightly(
    body: LedgerIngestRequest = Body(default_factory=LedgerIngestRequest),
    user=Depends(allow("operator", "admin")),
):
    with transaction() as conn:
        return ledger.ingest_pending(
            conn, user["id"], limit=body.limit, run_ids=body.run_ids
        )


@router.post("/cells/{cell_id}/rebuild")
def rebuild_cell(cell_id: int, user=Depends(allow("operator", "admin"))):
    with transaction() as conn:
        cell = ledger.search_cell(conn, cell_id)
        result = ledger.build_cell(conn, cell["run_id"], user["id"])
        result["rebuilt"] = True
        return result


@router.get("/cells/{cell_id}")
def view_cell(cell_id: int, _user=Depends(allow())):
    with transaction() as conn:
        return ledger.cell_detail(conn, cell_id)


@router.get("/cells/{cell_id}/materials")
def view_cell_materials(cell_id: int, _user=Depends(allow())):
    with transaction() as conn:
        ledger.search_cell(conn, cell_id)
        return {"cell_id": cell_id, "materials": ledger.list_material_rows(conn, cell_id)}


@router.post("/monthly-reports", status_code=201)
def publish_report(
    body: MonthlyReportRequest,
    response: Response,
    user=Depends(allow("operator", "admin")),
):
    period = _period_value(body)
    with transaction() as conn:
        result = ledger.publish_monthly_report(conn, period, user["id"])
        response.status_code = 200 if result.get("reused") else 201
        return result


@router.get("/monthly-reports")
def list_reports(_user=Depends(allow())):
    with transaction() as conn:
        return ledger.list_monthly_reports(conn)


@router.get("/monthly-reports/{period}")
def view_report(period: str, _user=Depends(allow())):
    with transaction() as conn:
        return ledger.get_monthly_report(conn, period)


# --- Convenience aliases at the collection root -----------------------------
alias_router = APIRouter(tags=["Reflow ledger"])


@alias_router.get("/monthly-reports")
def alias_list_reports(_user=Depends(allow())):
    with transaction() as conn:
        return ledger.list_monthly_reports(conn)


@alias_router.post("/monthly-reports", status_code=201)
def alias_publish_report(
    body: MonthlyReportRequest,
    response: Response,
    user=Depends(allow("operator", "admin")),
):
    period = _period_value(body)
    with transaction() as conn:
        result = ledger.publish_monthly_report(conn, period, user["id"])
        response.status_code = 200 if result.get("reused") else 201
        return result


@alias_router.get("/monthly-reports/{period}")
def alias_view_report(period: str, _user=Depends(allow())):
    with transaction() as conn:
        return ledger.get_monthly_report(conn, period)


@alias_router.get("/ledger/reports")
def alias_list_ledger_reports(_user=Depends(allow())):
    with transaction() as conn:
        return ledger.list_monthly_reports(conn)


@alias_router.post("/ledger/reports", status_code=201)
def alias_publish_ledger_report(
    body: MonthlyReportRequest,
    response: Response,
    user=Depends(allow("operator", "admin")),
):
    period = _period_value(body)
    with transaction() as conn:
        result = ledger.publish_monthly_report(conn, period, user["id"])
        response.status_code = 200 if result.get("reused") else 201
        return result


@alias_router.get("/ledger/reports/{period}")
def alias_view_ledger_report(period: str, _user=Depends(allow())):
    with transaction() as conn:
        return ledger.get_monthly_report(conn, period)
