from __future__ import annotations

import sys
import traceback

from .database import init_db, update_collection_batch
from .services.xianyu_collection import collect_batch


def main() -> int:
    if len(sys.argv) != 2:
        print("Usage: python -m app.xianyu_collection_worker <batch_id>", file=sys.stderr)
        return 2
    batch_id = int(sys.argv[1])
    init_db()
    try:
        collect_batch(batch_id)
        return 0
    except Exception as exc:
        update_collection_batch(batch_id, status="failed", error_message=str(exc) or repr(exc))
        traceback.print_exc()
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

