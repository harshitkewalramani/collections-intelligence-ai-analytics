"""Generate the synthetic demonstration package and build its database. Works fully offline.

    python ai_copilot/scripts/make_demo_data.py                 # data/demo/release + data/demo/collections_ai_demo.duckdb
    python ai_copilot/scripts/make_demo_data.py --seed 7 --accounts 5000
    python ai_copilot/scripts/make_demo_data.py --no-build      # CSV package only

Then start the app on the demo data with COLLECTIONS_DEMO=1 (see ai_copilot/README.md).
The output is synthetic: it is not, and does not stand in for, the external private dataset.
"""
from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from collections_ai import config, data, dataset, synthetic  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, default=config.DEMO_RELEASE_DIR, help="package folder")
    parser.add_argument("--db", type=Path, default=config.DEMO_DB_PATH, help="database to build")
    parser.add_argument("--seed", type=int, default=synthetic.DEFAULT_SEED)
    parser.add_argument("--accounts", type=int, default=synthetic.DEFAULT_ACCOUNTS)
    parser.add_argument("--no-build", action="store_true", help="write the CSV package only")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.WARNING)
    try:
        manifest = synthetic.generate_package(args.out, seed=args.seed, n_accounts=args.accounts)
    except (FileExistsError, ValueError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 2
    print(synthetic.DISCLAIMER)
    print(f"Package: {args.out} (seed {manifest['seed']}, {manifest['accounts']} accounts)")
    if args.no_build:
        return 0
    try:
        counts = data.build_database(args.out, args.db)
    except dataset.DatasetError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 2
    print(f"Database: {args.db}")
    for table, rows in counts.items():
        print(f"  {table}: {rows} rows")
    print("Start the app on this data with COLLECTIONS_DEMO=1 (see ai_copilot/README.md).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
