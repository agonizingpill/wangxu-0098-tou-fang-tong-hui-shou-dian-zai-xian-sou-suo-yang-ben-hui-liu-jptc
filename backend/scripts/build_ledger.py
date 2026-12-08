"""Nightly reflow ledger merge entry point.

Admits every ready sample window that has not yet occupied a ledger cell.
The operation is idempotent: reruns and resumed runs never create additional
cells.  Usage inside the backend container::

    python -m scripts.build_ledger [--limit 500] [--run-ids 1,2,3]

The API equivalent is ``POST /ledger/ingest``.
"""

import argparse
import json

from core.db import transaction
from domain.ledger import ingest_pending


def main() -> None:
    parser = argparse.ArgumentParser(description="并入回流总账（幂等）")
    parser.add_argument("--limit", type=int, default=500)
    parser.add_argument("--run-ids", default="", help="逗号分隔的 sample_runs.id，用于重算指定窗口")
    args = parser.parse_args()

    run_ids = [int(part) for part in args.run_ids.split(",") if part.strip()] or None
    with transaction() as conn:
        result = ingest_pending(conn, None, limit=args.limit, run_ids=run_ids)
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))


if __name__ == "__main__":
    main()
