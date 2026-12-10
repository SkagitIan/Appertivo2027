"""Read-only SQL guard for the ops console. Defence in depth: SELECT-only text checks, a read-only transaction,
a statement timeout, a row cap, and a table denylist for account and session data."""
import re

from django.db import connection, transaction

MAX_ROWS = 200
MAX_CELL = 2000
TIMEOUT_MS = 8000

BLOCKED_WORDS = re.compile(
    r"\b(pg_read_\w*|pg_ls_\w*|pg_stat_file|pg_sleep|pg_terminate_backend|pg_cancel_backend|lo_\w+|dblink\w*|copy|set_config|"
    r"insert|update|delete|drop|alter|truncate|create|grant|revoke|vacuum|call|execute|current_setting|pg_reload_conf|pg_file_\w*|into|pg_shadow|pg_authid|pg_user_mappings)\b", re.I)
BLOCKED_TABLES = re.compile(r"\b(accounts_user\w*|django_session|auth_\w+|accounts_passwordreset\w*)\b", re.I)


class Rejected(ValueError):
    pass


def check(sql):
    text = (sql or "").strip().rstrip(";").strip()
    if not text:
        raise Rejected("Empty query.")
    if ";" in text:
        raise Rejected("One statement only.")
    if "--" in text or "/*" in text:
        raise Rejected("Comments are not allowed.")
    if not re.match(r"(select|with)\b", text, re.I):
        raise Rejected("Only SELECT queries.")
    if BLOCKED_WORDS.search(text):
        raise Rejected("That function or keyword is not allowed.")
    if BLOCKED_TABLES.search(text):
        raise Rejected("Account and session tables are off limits.")
    return text


def _cell(value):
    if isinstance(value, (bytes, memoryview)):
        return f"<{len(bytes(value))} bytes>"
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    text = value if isinstance(value, str) else str(value)
    return text if len(text) <= MAX_CELL else text[:MAX_CELL] + f"... [{len(text)} chars]"


def run_select(sql, limit=MAX_ROWS):
    text = check(sql)
    limit = max(1, min(int(limit or MAX_ROWS), MAX_ROWS))
    with transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute("SET TRANSACTION READ ONLY")
            cursor.execute(f"SET LOCAL statement_timeout = {TIMEOUT_MS}")
            cursor.execute(text)
            columns = [c[0] for c in cursor.description or []]
            rows = cursor.fetchmany(limit + 1)
        transaction.set_rollback(True)
    truncated = len(rows) > limit
    return {"columns": columns, "rows": [[_cell(v) for v in row] for row in rows[:limit]], "truncated": truncated}
