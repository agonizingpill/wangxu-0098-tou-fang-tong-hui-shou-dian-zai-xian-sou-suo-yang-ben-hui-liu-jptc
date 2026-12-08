"""Execute asynchronous tasks from the durable queue."""

from core.errors import DomainError
from domain import ledger
from domain.samples import populate


def run(conn, kind, payload):
    if kind == "build_drop_samples":
        return populate(conn, payload["run"])
    if kind == "build_ledger_cell":
        return ledger.build_cell_job(conn, payload)
    if kind == "ledger_nightly_merge":
        return ledger.nightly_merge_job(conn, payload)
    raise DomainError(422, "未知的投放点样本任务")
