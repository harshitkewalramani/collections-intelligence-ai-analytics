from __future__ import annotations

import sys
import shutil
import os
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from collections_ai import config, data, semantic  # noqa: E402

# Git for Windows may be installed without being on PowerShell's PATH.
_git_candidate = Path(os.getenv("ProgramFiles", "C:/Program Files")) / "Git/cmd/git.exe"
GIT_EXECUTABLE = shutil.which("git") or (str(_git_candidate) if _git_candidate.exists() else None)

@pytest.fixture(scope="session")
def con(tmp_path_factory):
    from collections_ai import synthetic
    folder = tmp_path_factory.mktemp("safe_sql")
    synthetic.generate_package(folder / "release")
    data.build_database(folder / "release", folder / "demo.duckdb")
    connection = data.connect(folder / "demo.duckdb")
    yield connection
    connection.close()


@pytest.fixture(scope="session")
def reg():
    return semantic.registry()


def clear_app_caches() -> None:
    """Streamlit caches live for the whole process; clear them between databases."""
    import streamlit as st

    from collections_ai import privacy

    st.cache_resource.clear()
    st.cache_data.clear()
    privacy._private_names.cache_clear()
