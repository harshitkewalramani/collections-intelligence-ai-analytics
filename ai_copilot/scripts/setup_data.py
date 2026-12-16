"""Validate a locally supplied external private dataset and build the analytical database.

Nothing is downloaded. Supply the dataset in one of these ways:

  python ai_copilot/scripts/setup_data.py                      # uses data/release/ or data/release.zip
  python ai_copilot/scripts/setup_data.py --archive PATH.zip   # unpacks a ZIP into data/release/
  python ai_copilot/scripts/setup_data.py --release-dir PATH   # builds from an extracted folder in place
  python ai_copilot/scripts/setup_data.py --check              # validate only, build nothing

COLLECTIONS_RELEASE_DIR and COLLECTIONS_DB (environment or .env) override the default
locations for the app as well as for this script.
"""
from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from collections_ai import config, data, dataset  # noqa: E402

log = logging.getLogger("setup_data")


def _parse(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--archive", type=Path, help="local ZIP of the schema-compatible package")
    source.add_argument("--release-dir", type=Path, help="extracted package folder (contains golden/)")
    parser.add_argument("--db", type=Path, default=None, help="database path (default: COLLECTIONS_DB or data/)")
    parser.add_argument("--check", action="store_true", help="validate the dataset only")
    return parser.parse_args(argv)


def resolve_release_dir(args: argparse.Namespace, release_dir: Path, default_archive: Path) -> Path:
    """Return a validated package folder, unpacking a local archive if that is what was supplied."""
    if args.release_dir is not None:
        root = dataset.find_root(args.release_dir) if args.release_dir.is_dir() else None
        if root is None:
            raise dataset.DatasetError(f"{args.release_dir} is not a folder containing the package's golden/ folder")
        return root
    if (release_dir / "golden").is_dir():
        return release_dir
    archive = args.archive or (default_archive if default_archive.is_file() else None)
    if archive is None:
        raise dataset.DatasetError(dataset.missing_dataset_message(release_dir, default_archive))
    digest = dataset.sha256(archive)
    print(f"archive: {archive}\nsha256:  {digest} ({dataset.KNOWN_ARCHIVES.get(digest, 'not a known package; checked by schema')})")
    dataset.install_archive(archive, release_dir)
    return release_dir


def main(argv: list[str] | None = None, *, release_dir: Path | None = None,
         default_archive: Path | None = None, db_path: Path | None = None) -> int:
    args = _parse(argv)
    release_dir = release_dir or config.RELEASE_DIR
    default_archive = default_archive or config.DEFAULT_ARCHIVE
    db_path = args.db or db_path or config.DB_PATH
    try:
        root = resolve_release_dir(args, release_dir, default_archive)
        report = dataset.validate(root)
        if not report.ok:
            raise dataset.DatasetError(dataset.describe_failure(report))
        print(f"dataset: {root} (all {len(dataset.required_columns())} required files and columns present)")
        for name in report.optional_missing:
            print(f"note: optional {name} not found; {dataset.OPTIONAL_FILES[name]} is unavailable")
        if args.release_dir is not None and root.resolve() != config.RELEASE_DIR.resolve():
            print(f"note: the app reads documents from {config.RELEASE_DIR}; set COLLECTIONS_RELEASE_DIR={root} "
                  "in .env so it uses this folder too")
        if args.check:
            return 0
        counts = data.build_database(root, db_path)
    except dataset.DatasetError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 2
    for table, rows in counts.items():
        print(f"{table:15} {rows:>8,}")
    print("database:", db_path)
    return 0


if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING, format="%(message)s")
    sys.exit(main())
