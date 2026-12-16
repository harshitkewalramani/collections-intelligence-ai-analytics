"""Locate, validate and unpack a locally supplied schema-compatible dataset.

The dataset is never downloaded. The owner places the schema-compatible package on disk as a ZIP
archive or as an extracted folder, and this module checks that every file and column the
database build needs is present before anything is processed.
"""
from __future__ import annotations

import csv
import hashlib
import logging
import shutil
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

import sqlglot
from sqlglot import exp

from . import data

log = logging.getLogger(__name__)

# Informational only: lets the owner confirm which package they supplied. Not enforced,
# because any package with the expected files and columns can be loaded.
KNOWN_ARCHIVES: dict[str, str] = {}
# Optional files: without them the app still runs, with reduced features.
OPTIONAL_FILES = {
    "raw_snapshot/borrowers.csv": "local name lexicon used to mask borrower names typed into questions",
    "raw_snapshot/agents.csv": "local name lexicon used to mask agent names typed into questions",
    "dq_report/Data_Quality_Report.md": "document search over the data quality report",
    "docs/FINAL_README.md": "document search over the package README",
    "golden_docs/README.md": "document search over the golden-layer notes",
}
MAX_UNCOMPRESSED_BYTES = 2 * 1024**3
MAX_MEMBERS = 5000


class DatasetError(RuntimeError):
    """The local dataset is missing, incomplete or has an unexpected schema."""


@dataclass
class ValidationReport:
    root: Path
    missing_files: list[str] = field(default_factory=list)
    missing_columns: dict[str, list[str]] = field(default_factory=dict)
    empty_files: list[str] = field(default_factory=list)
    optional_missing: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not (self.missing_files or self.missing_columns or self.empty_files)

    def problems(self) -> list[str]:
        lines = [f"missing file: {name}" for name in self.missing_files]
        lines += [f"{name}: missing column(s) {', '.join(cols)}" for name, cols in self.missing_columns.items()]
        lines += [f"{name}: no data rows" for name in self.empty_files]
        return lines


def required_columns() -> dict[str, list[str]]:
    """Source CSV -> source columns read by data.TABLES, derived from the build expressions."""
    required: dict[str, list[str]] = {}
    for source, expressions in data.TABLES.values():
        tree = sqlglot.parse_one(f"SELECT {expressions} FROM t", read="duckdb")
        names: list[str] = []
        for column in tree.find_all(exp.Column):
            if column.name not in names:
                names.append(column.name)
        required[source] = names
    return required


def _header_and_first_row(path: Path) -> tuple[list[str], bool]:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.reader(handle)
        header = [name.strip() for name in next(reader, [])]
        has_row = next(reader, None) is not None
    return header, has_row


def validate(root: Path) -> ValidationReport:
    """Check required files, required columns and non-empty data without loading anything."""
    report = ValidationReport(root=root)
    for source, columns in required_columns().items():
        path = root / source
        if not path.is_file():
            report.missing_files.append(source)
            continue
        try:
            header, has_row = _header_and_first_row(path)
        except (OSError, UnicodeDecodeError, csv.Error) as error:
            report.missing_columns[source] = [f"<unreadable: {type(error).__name__}>"]
            continue
        absent = [name for name in columns if name not in header]
        if absent:
            report.missing_columns[source] = absent
        elif not has_row:
            report.empty_files.append(source)
    report.optional_missing = [name for name in OPTIONAL_FILES if not (root / name).is_file()]
    return report


def find_root(folder: Path) -> Path | None:
    """The package root is the folder holding golden/; it may sit one or more levels down."""
    if (folder / "golden").is_dir():
        return folder
    candidates = sorted({p.parent for p in folder.rglob("golden") if p.is_dir()}, key=lambda p: len(p.parts))
    return candidates[0] if candidates else None


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _check_archive(zf: zipfile.ZipFile) -> None:
    members = zf.infolist()
    if len(members) > MAX_MEMBERS:
        raise DatasetError(f"archive has {len(members)} entries; refusing more than {MAX_MEMBERS}")
    total = sum(member.file_size for member in members)
    if total > MAX_UNCOMPRESSED_BYTES:
        raise DatasetError(f"archive expands to {total:,} bytes; refusing more than {MAX_UNCOMPRESSED_BYTES:,}")
    for member in members:
        name = member.filename.replace("\\", "/")
        if name.startswith("/") or ".." in name.split("/") or ":" in name.split("/")[0]:
            raise DatasetError(f"archive entry has an unsafe path: {member.filename}")


def install_archive(archive: Path, target: Path) -> ValidationReport:
    """Validate a ZIP in a staging folder, then move its package root to target.

    target must not exist yet: an existing dataset folder is never overwritten or deleted.
    """
    if not archive.is_file():
        raise DatasetError(f"dataset archive not found: {archive}")
    if target.exists() and any(target.iterdir()):
        raise DatasetError(
            f"{target} already contains files. It was left untouched. Validate it with "
            "setup_data.py (no arguments), or move it aside before installing another archive.")
    staging = target.parent / f"_extract_{target.name}"
    if staging.exists():
        raise DatasetError(f"staging folder {staging} exists from an earlier run; remove it and retry")
    try:
        try:
            with zipfile.ZipFile(archive) as zf:
                _check_archive(zf)
                zf.extractall(staging)
        except zipfile.BadZipFile as error:
            raise DatasetError(f"{archive} is not a readable ZIP archive: {error}") from error
        root = find_root(staging)
        if root is None:
            raise DatasetError(f"{archive} does not contain a golden/ folder; it is not the schema-compatible package")
        report = validate(root)
        if not report.ok:
            raise DatasetError(describe_failure(report, archive))
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists():
            target.rmdir()  # empty, checked above
        shutil.move(str(root), str(target))
        report.root = target
        return report
    finally:
        shutil.rmtree(staging, ignore_errors=True)  # only the staging copy this call created


def describe_failure(report: ValidationReport, source: Path | None = None) -> str:
    where = source or report.root
    body = "\n".join(f"  - {line}" for line in report.problems())
    return f"The dataset at {where} is incomplete or has an unexpected schema:\n{body}"


def missing_dataset_message(release_dir: Path, archive: Path) -> str:
    return (
        "No local dataset found. Collections Intelligence does not download the external private data.\n"
        "To try the system without it, generate the synthetic demo instead:\n"
        "  python ai_copilot/scripts/make_demo_data.py   (then set COLLECTIONS_DEMO=1)\n"
        "To use your own copy of the schema-compatible package (schema-compatible package), either:\n"
        f"  1. save the ZIP as {archive} and rerun this script, or\n"
        "  2. run: python ai_copilot/scripts/setup_data.py --archive <path to zip>, or\n"
        f"  3. extract it so that {release_dir / 'golden'} exists, or set COLLECTIONS_RELEASE_DIR\n"
        "     (environment or .env) to an extracted package folder.\n"
        "See ai_copilot/README.md (Quick start; Using the original schema-compatible dataset)."
    )
