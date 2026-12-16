"""Parser-based SQL validation and bounded read-only execution.

Allowlist design: a statement is rejected unless every node, table and function is permitted.
The database connection adds a second layer (read-only, no external access).
"""
from __future__ import annotations

import logging
import threading
from dataclasses import dataclass, field
from typing import Any

import duckdb
import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError

from . import data

log = logging.getLogger(__name__)

ALLOWED_TABLES = frozenset(data.TABLES)
IDENTIFIER_COLUMNS = frozenset({"account_id", "borrower_id", "payment_id", "call_id", "target_id",
                                "agent_id", "visit_id", "ptp_id"})
MAX_ROWS = 500
TIMEOUT_SECONDS = 15.0

_ALLOWED_FUNCTION_NAMES = frozenset("""
abs avg cast ceil ceiling coalesce concat count count_if countif date date_add date_diff datediff date_part
date_sub date_trunc day dayofweek extract floor greatest if ifnull lag lead least length lower ln log max
median min mod month nullif percentile_cont quantile quantile_cont rank dense_rank row_number round
sqrt stddev stddev_pop stddev_samp strftime time_to_str str_to_time substr substring sum timestamp_trunc
trim try_cast upper variance var_pop var_samp year quarter week first last any_value ntile
""".split())
# Operators that sqlglot models as Func subclasses.
_ALLOWED_OPERATORS = (exp.And, exp.Or, exp.Xor, exp.Case, exp.Cast, exp.TryCast)
_FORBIDDEN_NODES = tuple(getattr(exp, n) for n in (
    "Insert", "Update", "Delete", "Create", "Drop", "Alter", "Command", "Copy", "Merge", "Pragma", "Set",
    "Attach", "Detach", "Use", "TruncateTable", "Into", "Grant", "Transaction", "Commit", "Rollback",
) if hasattr(exp, n))


class UnsafeSQLError(ValueError):
    """Raised when a statement is not provably a permitted read-only query."""


class QueryTimeoutError(RuntimeError):
    pass


class QueryError(RuntimeError):
    """A permitted query that the database could not run."""


@dataclass
class QueryResult:
    sql: str
    columns: list[str]
    rows: list[tuple[Any, ...]]
    truncated: bool = False
    params: dict[str, Any] = field(default_factory=dict)

    def records(self) -> list[dict[str, Any]]:
        return [dict(zip(self.columns, r)) for r in self.rows]


def validate(sql: str) -> str:
    """Return the stripped statement, or raise UnsafeSQLError."""
    if len(sql) > 8000:
        raise UnsafeSQLError("Query is too long.")
    try:
        statements = [s for s in sqlglot.parse(sql, read="duckdb") if s is not None]
    except (SqlglotError, RecursionError) as exc:
        raise UnsafeSQLError(f"Could not parse SQL: {str(exc)[:200]}") from exc
    if len(statements) != 1:
        raise UnsafeSQLError("Exactly one statement is allowed.")
    tree = statements[0]
    if not isinstance(tree, (exp.Select, exp.Union, exp.Intersect, exp.Except)):
        raise UnsafeSQLError("Only SELECT queries are allowed.")

    cte_names = {cte.alias_or_name.lower() for cte in tree.find_all(exp.CTE)}
    for node in tree.walk():
        if isinstance(node, _FORBIDDEN_NODES):
            raise UnsafeSQLError(f"{type(node).__name__} is not allowed.")
        if isinstance(node, exp.With) and node.args.get("recursive"):
            raise UnsafeSQLError("Recursive CTEs are not allowed.")
        if isinstance(node, exp.Table):
            # A quoted string in FROM is how DuckDB reads files: reject it.
            if not isinstance(node.this, exp.Identifier):
                raise UnsafeSQLError("Table functions are not allowed.")
            if node.args.get("db") or node.args.get("catalog"):
                raise UnsafeSQLError("Schema-qualified names are not allowed.")
            name = node.name.lower()
            if name not in ALLOWED_TABLES and name not in cte_names:
                raise UnsafeSQLError(f"Table '{node.name}' is not approved.")
        if isinstance(node, exp.Column) and node.name.lower() in data.SENSITIVE_COLUMNS:
            raise UnsafeSQLError(f"Column '{node.name}' is restricted.")
        if isinstance(node, (exp.Func, exp.DPipe)) and not isinstance(node, _ALLOWED_OPERATORS):
            _check_function(node)
    return sql.strip().rstrip(";").strip()


def _check_function(node: exp.Expression) -> None:
    if isinstance(node, exp.Anonymous):
        name = node.name.lower()
    elif isinstance(node, exp.DPipe):
        name = "concat"
    else:
        name = node.sql_name().lower()
    if name not in _ALLOWED_FUNCTION_NAMES:
        raise UnsafeSQLError(f"Function '{name}' is not allowed.")
    # Identifiers may be counted or compared, never reshaped (that would defeat redaction).
    if isinstance(node, (exp.Count, exp.If, exp.Coalesce)):
        return
    for column in node.find_all(exp.Column):
        if (column.name.lower() in IDENTIFIER_COLUMNS and column.find_ancestor(exp.Count) is None
                and column.find_ancestor(exp.Select) is node.find_ancestor(exp.Select)):
            raise UnsafeSQLError(f"Function '{name}' may not be applied to identifier '{column.name}'.")


def execute(con: duckdb.DuckDBPyConnection, sql: str, params: dict[str, Any] | None = None,
            max_rows: int = MAX_ROWS, timeout: float = TIMEOUT_SECONDS) -> QueryResult:
    """Validate then run a query with a row cap and a timeout."""
    safe = validate(sql)
    cursor = con.cursor()  # a cursor per query keeps interrupts from leaking across callers
    timer = threading.Timer(timeout, cursor.interrupt)
    timer.start()
    try:
        cursor.execute(safe, params) if params else cursor.execute(safe)
        columns = [c[0] for c in cursor.description]
        rows = cursor.fetchmany(max_rows + 1)
    except duckdb.InterruptException as exc:
        raise QueryTimeoutError(f"Query exceeded {timeout:.1f}s.") from exc
    except duckdb.Error as exc:
        raise QueryError(str(exc)[:300]) from exc
    finally:
        timer.cancel()
        cursor.close()
    log.info("query returned %s rows", min(len(rows), max_rows))
    return QueryResult(sql=safe, columns=columns, rows=rows[:max_rows],
                       truncated=len(rows) > max_rows, params=dict(params or {}))
