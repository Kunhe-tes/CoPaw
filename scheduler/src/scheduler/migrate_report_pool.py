# -*- coding: utf-8 -*-
"""Create or upgrade personal report-pool storage."""

import argparse
import asyncio
import json

from .app.database.connection import close_db_connection, init_db_connection
from .app.database.schema import apply_report_pool_schema


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    return parser.parse_args(argv)


async def main(argv=None) -> None:
    args = parse_args(argv)
    db = None
    try:
        db = await init_db_connection()
        if args.apply:
            await apply_report_pool_schema(db)
        print(json.dumps({"applied": args.apply}, ensure_ascii=False))
    finally:
        if db is not None:
            await close_db_connection()


if __name__ == "__main__":
    asyncio.run(main())
