"""Table-bound categorical value checks (audit F09)."""
from __future__ import annotations

import pytest

from collections_ai import tools


@pytest.fixture()
def box(con):
    tools._DOMAINS.clear()
    return tools.Toolbox(con, graph_loader=lambda: None, kb_loader=lambda: None)


def stored(con, table, column):
    return {r[0] for r in con.execute(f"SELECT DISTINCT {column} FROM {table}").fetchall()}


def test_status_values_differ_between_tables(con):
    # The premise of the audit finding: KEPT is a promise status, never an account status.
    assert "KEPT" in stored(con, "promises", "status") and "KEPT" not in stored(con, "accounts", "status")


@pytest.mark.parametrize("sql", [
    "SELECT COUNT(*) AS value FROM accounts WHERE status='KEPT'",               # audit example
    "SELECT COUNT(*) AS value FROM accounts a WHERE a.status = 'KEPT'",         # alias
    "SELECT COUNT(*) AS value FROM accounts AS a WHERE a.status IN ('ACTIVE', 'KEPT')",
    "SELECT COUNT(*) AS value FROM promises p WHERE p.status = 'ACTIVE'",       # the reverse mistake
    "SELECT COUNT(*) AS value FROM promises p JOIN accounts a ON a.account_id = p.account_id WHERE a.status = 'KEPT'",
])
def test_value_from_another_table_is_rejected(box, sql):
    with pytest.raises(ValueError, match="is not a stored value of"):
        box.run_sql(sql, require_aggregate=True)
    with pytest.raises(ValueError, match="is not a stored value of"):
        box.run_sql(sql)  # typed SQL is checked too


@pytest.mark.parametrize("sql", [
    "SELECT COUNT(*) AS value FROM accounts WHERE status='ACTIVE'",
    "SELECT COUNT(*) AS value FROM promises p WHERE p.status = 'KEPT'",
    "SELECT COUNT(*) AS value FROM promises p JOIN accounts a ON a.account_id = p.account_id "
    "WHERE p.status = 'KEPT' AND a.status = 'ACTIVE'",
    "SELECT COUNT(*) AS value FROM payments p WHERE p.payment_status = 'SUCCESS'",
    "SELECT SUM(p.amount) AS value FROM payments p JOIN accounts a ON p.account_id=a.account_id "
    "WHERE p.payment_status='SUCCESS' AND a.loan_type='PERSONAL'",
])
def test_valid_filters_still_run(box, con, sql):
    result = box.run_sql(sql, require_aggregate=True)
    assert result["rows"][0]["value"] == pytest.approx(float(con.execute(sql).fetchone()[0]))


def test_error_names_the_table_and_lists_its_values(box, con):
    with pytest.raises(ValueError) as error:
        box.run_sql("SELECT COUNT(*) AS value FROM accounts WHERE status='KEPT'")
    message = str(error.value)
    assert "accounts.status" in message
    assert all(v in message for v in stored(con, "accounts", "status"))
    assert "BROKEN" not in message  # promise statuses are not offered as account statuses


def test_unsafe_sql_is_still_refused_before_value_checks(box):
    from collections_ai import sqlsafe
    with pytest.raises(sqlsafe.UnsafeSQLError):
        box.run_sql("DELETE FROM accounts WHERE status='KEPT'")
