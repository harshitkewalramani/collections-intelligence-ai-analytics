"""Local dataset setup: no downloads, clear errors, schema validation and a working build.

Every test uses a small generated package in a temporary folder. The real dataset and the
real database are never read or modified here.
"""
from __future__ import annotations
from conftest import GIT_EXECUTABLE

import csv
import importlib.util
import shutil
import socket
import subprocess
import urllib.request
import zipfile
from pathlib import Path

import duckdb
import pytest
import sqlglot
from sqlglot import exp

from collections_ai import config, data, dataset

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "setup_data.py"
SAMPLE = {"TIMESTAMP": "2026-02-01 10:00:00", "DATE": "2026-02-01", "DECIMAL": "100.50",
          "INT": "3", "BOOLEAN": "false"}


def _setup_module():
    spec = importlib.util.spec_from_file_location("setup_data_under_test", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _sample_values() -> dict[str, dict[str, str]]:
    """Per source file, one valid value per required column, typed from the build's CASTs."""
    values: dict[str, dict[str, str]] = {}
    for source, expressions in data.TABLES.values():
        tree = sqlglot.parse_one(f"SELECT {expressions} FROM t", read="duckdb")
        row: dict[str, str] = {}
        for column in tree.find_all(exp.Column):
            cast = column.find_ancestor(exp.Cast)
            kind = cast.to.this.name if cast else ""
            row[column.name] = next((v for k, v in SAMPLE.items() if kind.startswith(k)), f"{column.name}_1")
        values[source] = row
    return values


def make_package(root: Path, rows: int = 2) -> Path:
    """A minimal package: every required file plus a sensitive column that must never load."""
    for source, row in _sample_values().items():
        path = root / source
        path.parent.mkdir(parents=True, exist_ok=True)
        header = list(row) + ["payment_reference"]
        with path.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            writer.writerow(header)
            for _ in range(rows):
                writer.writerow([row[name] for name in row] + ["REF-SECRET"])
    borrowers = root / "raw_snapshot" / "borrowers.csv"
    borrowers.parent.mkdir(parents=True, exist_ok=True)
    borrowers.write_text("borrower_id,name,phone,email\nB1,Test Person,9000000000,t@example.com\n", encoding="utf-8")
    return root


def make_zip(package: Path, archive: Path, prefix: str = "Package_V3/") -> Path:
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as zf:
        for path in sorted(package.rglob("*")):
            if path.is_file():
                zf.write(path, prefix + path.relative_to(package).as_posix())
    return archive


@pytest.fixture
def no_network(monkeypatch):
    """Fail the test if anything tries to open a connection or fetch a URL."""
    def refuse(*args, **kwargs):
        raise AssertionError("setup attempted network access")
    monkeypatch.setattr(socket, "create_connection", refuse)
    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(urllib.request, "urlopen", refuse)
    monkeypatch.setattr(urllib.request, "urlretrieve", refuse)


@pytest.fixture
def setup_script():
    return _setup_module()


def run(setup_script, tmp_path, argv, **overrides):
    paths = {"release_dir": tmp_path / "data" / "release", "default_archive": tmp_path / "data" / "release.zip",
             "db_path": tmp_path / "data" / "test.duckdb"}
    paths.update(overrides)
    return setup_script.main(argv, **paths), paths


def test_required_columns_are_source_columns_for_every_table():
    required = dataset.required_columns()
    assert set(required) == {source for source, _ in data.TABLES.values()}
    attribution = required["attribution/attribution_results.csv"]
    assert "touch_timestamp" in attribution and "touch_at" not in attribution
    assert {"payment_id", "amount", "event_at"} <= set(required["feature/recovery_payment_base_v1.csv"])
    assert not set().union(*required.values()) & data.SENSITIVE_COLUMNS


def test_setup_code_contains_no_download_path():
    for path in (SCRIPT, Path(dataset.__file__)):
        source = path.read_text(encoding="utf-8")
        for token in ("urllib", "requests", "httpx", "urlretrieve", "github.com", "http://", "https://"):
            assert token not in source, f"{path.name} contains {token}"


def test_fresh_install_without_dataset_fails_clearly_and_offline(setup_script, tmp_path, no_network, capsys):
    code, paths = run(setup_script, tmp_path, [])
    err = capsys.readouterr().err
    assert code == 2
    assert "does not download" in err and "release.zip" in err and "--archive" in err
    assert not paths["db_path"].exists() and not paths["release_dir"].exists()


def test_local_archive_installs_and_builds(setup_script, tmp_path, no_network, capsys):
    archive = make_zip(make_package(tmp_path / "src", rows=3), tmp_path / "supplied.zip")
    code, paths = run(setup_script, tmp_path, ["--archive", str(archive)])
    out = capsys.readouterr().out
    assert code == 0, out
    assert (paths["release_dir"] / "golden").is_dir() and archive.exists()
    assert not list(paths["release_dir"].parent.glob("_extract_*"))
    con = duckdb.connect(str(paths["db_path"]), read_only=True)
    try:
        assert con.execute("SELECT COUNT(*) FROM payments").fetchone()[0] == 3
        assert {t for (t,) in con.execute("SHOW TABLES").fetchall()} == set(data.TABLES)
        columns = {c for (c,) in con.execute("SELECT column_name FROM information_schema.columns").fetchall()}
    finally:
        con.close()
    assert not columns & data.SENSITIVE_COLUMNS
    assert "not a known package" in out


def test_default_archive_location_is_picked_up(setup_script, tmp_path, no_network):
    (tmp_path / "data").mkdir()
    make_zip(make_package(tmp_path / "src"), tmp_path / "data" / "release.zip")
    code, paths = run(setup_script, tmp_path, [])
    assert code == 0 and paths["db_path"].exists()


def test_extracted_folder_builds_in_place(setup_script, tmp_path, no_network):
    package = make_package(tmp_path / "elsewhere" / "Package_V3")
    code, paths = run(setup_script, tmp_path, ["--release-dir", str(tmp_path / "elsewhere")])
    assert code == 0 and paths["db_path"].exists()
    assert (package / "golden").is_dir() and not paths["release_dir"].exists()


def test_no_relocation_note_when_folder_is_the_configured_one(setup_script, tmp_path, monkeypatch, capsys):
    package = make_package(tmp_path / "pkg")
    monkeypatch.setattr(config, "RELEASE_DIR", package)
    monkeypatch.chdir(tmp_path)
    code, _ = run(setup_script, tmp_path, ["--check", "--release-dir", "pkg"])
    assert code == 0 and "COLLECTIONS_RELEASE_DIR" not in capsys.readouterr().out
    code, _ = run(setup_script, tmp_path, ["--check", "--release-dir", str(tmp_path / "src_missing_ok")])
    assert code == 2


def test_check_mode_validates_without_building(setup_script, tmp_path, no_network):
    make_package(tmp_path / "data" / "release")
    code, paths = run(setup_script, tmp_path, ["--check"])
    assert code == 0 and not paths["db_path"].exists()


def test_missing_file_is_named_and_nothing_is_built(setup_script, tmp_path, capsys):
    package = make_package(tmp_path / "data" / "release")
    (package / "golden" / "golden_calls.csv").unlink()
    code, paths = run(setup_script, tmp_path, [])
    assert code == 2
    assert "missing file: golden/golden_calls.csv" in capsys.readouterr().err
    assert not paths["db_path"].exists()


def test_missing_column_is_named_and_existing_database_kept(setup_script, tmp_path, capsys):
    package = make_package(tmp_path / "data" / "release")
    path = package / "golden" / "dim_accounts.csv"
    rows = list(csv.reader(path.open(encoding="utf-8")))
    keep = [i for i, name in enumerate(rows[0]) if name != "loan_type"]
    with path.open("w", newline="", encoding="utf-8") as handle:
        csv.writer(handle).writerows([[r[i] for i in keep] for r in rows])
    db = tmp_path / "data" / "test.duckdb"
    db.write_bytes(b"previous database")
    code, _ = run(setup_script, tmp_path, [])
    assert code == 2
    assert "golden/dim_accounts.csv: missing column(s) loan_type" in capsys.readouterr().err
    assert db.read_bytes() == b"previous database"


def test_header_only_file_is_reported_as_incomplete(setup_script, tmp_path, capsys):
    package = make_package(tmp_path / "data" / "release")
    path = package / "golden" / "dim_campaigns.csv"
    path.write_text(path.read_text(encoding="utf-8").splitlines()[0] + "\n", encoding="utf-8")
    code, _ = run(setup_script, tmp_path, [])
    assert code == 2 and "golden/dim_campaigns.csv: no data rows" in capsys.readouterr().err


def test_wrong_value_types_fail_with_file_name_and_no_partial_database(tmp_path):
    package = make_package(tmp_path / "release")
    path = package / "golden" / "golden_calls.csv"
    rows = list(csv.reader(path.open(encoding="utf-8")))
    rows[1][rows[0].index("duration_sec")] = "not-a-number"
    with path.open("w", newline="", encoding="utf-8") as handle:
        csv.writer(handle).writerows(rows)
    db = tmp_path / "out.duckdb"
    with pytest.raises(dataset.DatasetError, match="golden/golden_calls.csv could not be loaded"):
        data.build_database(package, db)
    assert not db.exists() and not db.with_suffix(".building").exists()


def test_archive_never_overwrites_an_existing_dataset_folder(setup_script, tmp_path, capsys):
    release = tmp_path / "data" / "release"
    release.mkdir(parents=True)
    keep = release / "owner_file.txt"
    keep.write_text("keep me", encoding="utf-8")
    archive = make_zip(make_package(tmp_path / "src"), tmp_path / "supplied.zip")
    code, _ = run(setup_script, tmp_path, ["--archive", str(archive)])
    assert code == 2 and "left untouched" in capsys.readouterr().err
    assert keep.read_text(encoding="utf-8") == "keep me" and not (release / "golden").exists()


def test_invalid_archive_is_rejected_and_staging_removed(setup_script, tmp_path, capsys):
    package = make_package(tmp_path / "src")
    (package / "feature" / "recovery_payment_base_v1.csv").unlink()
    archive = make_zip(package, tmp_path / "incomplete.zip")
    code, paths = run(setup_script, tmp_path, ["--archive", str(archive)])
    assert code == 2 and "missing file: feature/recovery_payment_base_v1.csv" in capsys.readouterr().err
    assert not paths["release_dir"].exists() and not list((tmp_path / "data").glob("_extract_*"))


@pytest.mark.parametrize("content, expected", [
    (b"not a zip", "not a readable ZIP"),
    (None, "unsafe path"),
    ("nogolden", "does not contain a golden/ folder"),
])
def test_bad_archives_are_refused(setup_script, tmp_path, capsys, content, expected):
    archive = tmp_path / "bad.zip"
    if content is None:
        with zipfile.ZipFile(archive, "w") as zf:
            zf.writestr("../escape.csv", "a\n1\n")
    elif content == "nogolden":
        with zipfile.ZipFile(archive, "w") as zf:
            zf.writestr("Package/readme.txt", "hello")
    else:
        archive.write_bytes(content)
    code, _ = run(setup_script, tmp_path, ["--archive", str(archive)])
    assert code == 2 and expected in capsys.readouterr().err
    assert not (tmp_path / "escape.csv").exists()


def test_release_dir_and_database_can_be_configured_in_dotenv(monkeypatch, tmp_path):
    for key in ("COLLECTIONS_RELEASE_DIR", "COLLECTIONS_DB", "COLLECTIONS_DEMO"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(config, "REPO_DIR", tmp_path)
    (tmp_path / ".env").write_text("GEMINI_API_KEY=unused\nCOLLECTIONS_RELEASE_DIR=local/pkg\n", encoding="utf-8")
    assert config._setting("COLLECTIONS_RELEASE_DIR", tmp_path / "default") == tmp_path / "local" / "pkg"
    monkeypatch.setenv("COLLECTIONS_RELEASE_DIR", str(tmp_path / "from_env"))
    assert config._setting("COLLECTIONS_RELEASE_DIR", tmp_path / "default") == tmp_path / "from_env"
    assert config._setting("COLLECTIONS_DB", tmp_path / "default.duckdb") == tmp_path / "default.duckdb"


@pytest.mark.skipif(GIT_EXECUTABLE is None, reason="git not on PATH")
@pytest.mark.parametrize("path", ["data/release.zip", "data/release/golden/dim_accounts.csv",
                                  "data/collections_ai.duckdb", "Collections Intelligence_Data_Sanitized.zip",
                                  "elsewhere/borrowers.csv", ".local/release_remediation/sanitized_v1.0-final.zip"])
def test_dataset_files_are_git_ignored(path):
    result = subprocess.run([GIT_EXECUTABLE, "check-ignore", "-q", "--no-index", path], cwd=config.REPO_DIR)
    assert result.returncode == 0, f"{path} is not ignored"
