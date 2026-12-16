"""Regressions for individual financial records disguised as aggregates."""
import pytest

from collections_ai import sqlsafe, tools


@pytest.mark.parametrize("sql", [
    "SELECT account_id, SUM(amount) FROM payments GROUP BY account_id",
    "SELECT amount, COUNT(*) FROM payments GROUP BY amount",
    "SELECT SUM(amount) FROM payments GROUP BY amount",
    "SELECT amount, COUNT(*) OVER () FROM payments",
    "SELECT SUM(amount) FROM payments WHERE account_id = 'ACC0000001'",
    "SELECT SUM(p.amount) FROM payments p JOIN accounts a ON a.account_id=p.account_id AND a.account_id='ACC0000001'",
    "SELECT SUM(x.amount) FROM payments p JOIN (SELECT SUM(amount) AS amount FROM payments WHERE account_id='ACC0000001') x ON TRUE",
    "SELECT (SELECT amount FROM payments LIMIT 1), COUNT(*) FROM payments",
    "WITH x AS (SELECT amount FROM payments) SELECT SUM(amount) FROM x",
])
def test_external_sql_rejects_individual_grain(sql):
    with pytest.raises(sqlsafe.UnsafeSQLError):
        tools._require_aggregate(sql)


@pytest.mark.parametrize("sql", [
    "SELECT SUM(amount) FROM payments",
    "SELECT payment_method, SUM(amount) FROM payments GROUP BY payment_method",
    "SELECT COUNT(DISTINCT account_id) FROM payments",
])
def test_external_sql_accepts_segment_aggregates(sql):
    tools._require_aggregate(sql)
