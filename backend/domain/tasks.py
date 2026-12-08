"""Execute an asynchronous search sample materialization from the durable queue."""

from core.errors import DomainError
from domain.samples import populate


def run(conn, kind, payload):
    if kind != "build_drop_samples":
        raise DomainError(422, "未知的投放点样本任务")
    return populate(conn, payload["run"])
