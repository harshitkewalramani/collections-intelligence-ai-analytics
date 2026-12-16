"""Independent project boundaries and safe runtime defaults."""
from conftest import GIT_EXECUTABLE
from pathlib import Path
import subprocess
from collections_ai import config, synthetic, neo4j_io

ROOT = Path(__file__).resolve().parents[2]

def test_default_paths_belong_to_this_repository():
    assert config.REPO_DIR == ROOT
    assert config.DEMO and config.DB_PATH.is_relative_to(ROOT)
    assert config.RELEASE_DIR.is_relative_to(ROOT)
    assert not (ROOT / ".git").is_file()
    if GIT_EXECUTABLE:
        tracked = subprocess.check_output([GIT_EXECUTABLE,"ls-files"],cwd=ROOT).decode().splitlines()
        assert ".env" not in tracked  # Legitimate ignored local provider configuration is allowed.

def test_default_neo4j_is_separate(monkeypatch, tmp_path):
    # Default when no local runtime file exists; an installed .local/neo4j_runtime.json must not change this test.
    monkeypatch.setattr(config, "REPO_DIR", tmp_path)
    monkeypatch.delenv("NEO4J_URI", raising=False)
    monkeypatch.setenv("NEO4J_PASSWORD", "test-only")
    monkeypatch.setattr(neo4j_io, "connect", lambda uri, user, password: uri)
    assert neo4j_io.configured_driver() == "bolt://localhost:17687"


def test_installed_runtime_file_points_to_the_dedicated_port(monkeypatch, tmp_path):
    (tmp_path / ".local").mkdir()
    (tmp_path / ".local/neo4j_runtime.json").write_text(
        '{"uri": "bolt://127.0.0.1:17687", "user": "neo4j", "password": "test-only"}', encoding="utf-8")
    monkeypatch.setattr(config, "REPO_DIR", tmp_path)
    for name in ("NEO4J_URI", "NEO4J_USER", "NEO4J_PASSWORD"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(neo4j_io, "connect", lambda uri, user, password: uri)
    assert neo4j_io.configured_driver() == "bolt://127.0.0.1:17687"

def test_no_original_findings_or_binary_deliverables():
    assert not (ROOT / "notebook").exists()
    assert not list(ROOT.glob("*.docx")) and not list(ROOT.glob("*.xlsx")) and not list(ROOT.glob("*.pptx"))
    for report in (ROOT / "ai_copilot/eval/results").glob("*.json"):
        import json
        assert json.loads(report.read_text())["source_sha256"]  # Only independently sourced synthetic reports.
    registry = (ROOT / "ai_copilot/config/metrics.yaml").read_text()
    # The registry holds definitions only: it must quote no observed figures from any dataset.
    # Allowed numerals are design parameters (DPD bucket bounds, 30-day windows, file numbers, the data year).
    import re
    for token in re.findall(r"\d[\d.,]*%?", registry):
        digits = token.rstrip(".,%")
        assert "%" not in token, f"percentage literal in registry: {token}"
        assert len(digits.replace(".", "").replace(",", "")) < 4 or digits == "2026", f"figure in registry: {token}"
    for wording in ("memo", "original analysis", "observed value"):
        assert wording not in registry.lower(), wording
