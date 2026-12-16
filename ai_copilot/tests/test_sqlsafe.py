import pytest

from collections_ai import semantic, sqlsafe

SAFE = [
    "SELECT COUNT(*) FROM payments",
    "WITH m AS (SELECT date_trunc('month', event_at) AS mth, SUM(amount) AS s FROM payments GROUP BY 1) SELECT * FROM m ORDER BY mth",
    "SELECT a.loan_type, COUNT(DISTINCT p.account_id) FROM payments p JOIN accounts a ON a.account_id = p.account_id GROUP BY 1",
    "SELECT CASE WHEN dpd > 0 AND dpd <= 30 THEN 'x' ELSE 'y' END AS b, COUNT(*) FROM accounts GROUP BY 1",
]

UNSAFE = [
    "DELETE FROM payments",
    "DROP TABLE payments",
    "UPDATE accounts SET dpd = 0",
    "INSERT INTO payments SELECT * FROM payments",
    "CREATE TABLE x AS SELECT 1",
    "SELECT 1; SELECT 2",
    "SELECT 1; DROP TABLE payments",
    "COPY payments TO 'out.csv'",
    "ATTACH 'x.db' AS x",
    "PRAGMA database_list",
    "SET enable_external_access = true",
    "SELECT * FROM read_csv_auto('data/release/clean/borrowers.csv')",
    "SELECT * FROM 'data/release/clean/borrowers.csv'",
    "SELECT * FROM information_schema.tables",
    "SELECT * FROM main.payments",
    "SELECT * FROM borrowers",
    "SELECT getenv('PATH')",
    "SELECT read_text('.env')",
    "SELECT * FROM range(100000000)",
    "SELECT phone FROM accounts",
    "SELECT substr(account_id, 4) FROM payments",
    "SELECT 'x' || borrower_id FROM accounts",
    "WITH RECURSIVE t AS (SELECT 1 UNION ALL SELECT 1 FROM t) SELECT * FROM t",
    "SELECT * INTO y FROM payments",
    "not sql at all (((",
]


@pytest.mark.parametrize("sql", SAFE)
def test_safe_queries_run(con, sql):
    assert sqlsafe.execute(con, sql).rows


@pytest.mark.parametrize("sql", UNSAFE)
def test_unsafe_queries_rejected(sql):
    with pytest.raises(sqlsafe.UnsafeSQLError):
        sqlsafe.validate(sql)


def test_keywords_inside_strings_are_not_blocked():
    assert sqlsafe.validate("SELECT COUNT(*) FROM campaigns WHERE campaign_name = 'DROP TABLE delete'")


def test_every_registry_statement_passes_the_validator():
    reg = semantic.registry()
    for metric_id in reg.metrics:
        for dim in [None, *reg.supported_dimensions(metric_id)]:
            sqlsafe.validate(reg.build_sql(metric_id, dim))


def test_row_limit(con):
    result = sqlsafe.execute(con, "SELECT amount FROM payments", max_rows=5)
    assert len(result.rows) == 5 and result.truncated


def test_timeout(con):
    heavy = "SELECT SUM(CAST(a.amount AS DOUBLE) * CAST(b.amount AS DOUBLE) * CAST(c.amount AS DOUBLE)) FROM payments a CROSS JOIN payments b CROSS JOIN payments c"
    with pytest.raises(sqlsafe.QueryTimeoutError):
        sqlsafe.execute(con, heavy, timeout=0.5)
