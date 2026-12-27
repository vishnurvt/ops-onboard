"""Time clean imports of increasing size, then one more import on top of that history.

    python scripts/benchmark.py                       # temporary SQLite file
    python scripts/benchmark.py --url postgresql+psycopg://...   # disposable database only
"""
from __future__ import annotations

import argparse
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ops_onboard.demo import encode, sample_rows
from ops_onboard.service import Platform


def feed(count: int, tag: str) -> bytes:
    base = sample_rows("alpha", dirty=False)
    rows = [row | {"eventId": f"{tag}-{i // len(base)}-{row['eventId']}"} for i, row in ((i, base[i % len(base)]) for i in range(count))]
    return encode(rows, "json")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--url", help="SQLAlchemy URL of a disposable database")
    parser.add_argument("--sizes", type=int, nargs="+", default=[1000, 5000, 10000])
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as directory:
        platform = Platform(args.url or f"sqlite:///{Path(directory) / 'bench.db'}")
        platform.initialize()
        print(f"{'rows':>8} {'history before':>15} {'seconds':>9} {'rows/s':>9}")
        history = 0
        for size in args.sizes:
            payload = feed(size, f"{time.time_ns()}")
            started = time.perf_counter()
            report = platform.ingest("alpha", payload, f"bench-{size}.json")
            elapsed = time.perf_counter() - started
            assert report["accepted"] == size, report
            print(f"{size:>8,} {history:>15,} {elapsed:>9.2f} {size / elapsed:>9,.0f}")
            history += size
        platform.factory.kw["bind"].dispose()


if __name__ == "__main__":
    main()
