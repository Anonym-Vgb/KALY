"""SQLite / PostgreSQL compatibility layer for Campus Numérique.

SQLite remains the local-development default. When DATABASE_URL is configured,
PostgreSQL is used and the legacy SQLite-oriented query style is translated at
this boundary, so routes can share the same logic.
"""
from __future__ import annotations

import itertools
import os
import re
import sqlite3
from typing import Any, Iterable

_DATABASE_URL = os.environ.get("DATABASE_URL", "").strip()
_SAVEPOINT_IDS = itertools.count(1)
_KNOWN_ID_TABLES: set[str] = set()
_BIND_TOKEN = "\x01CAMPUS_BIND\x02"


def _live_topic_for_statement(statement: str):
    """Return a content-free live-update topic for a successful SQL mutation."""
    text = str(statement or "").strip()
    match = re.match(r"(?is)^INSERT\s+(?:OR\s+(?:IGNORE|REPLACE)\s+)?INTO\s+([\w]+)", text)
    if not match:
        match = re.match(r"(?is)^UPDATE\s+([\w]+)", text)
    if not match:
        match = re.match(r"(?is)^DELETE\s+FROM\s+([\w]+)", text)
    if not match:
        match = re.match(r"(?is)^REPLACE\s+INTO\s+([\w]+)", text)
    if not match:
        match = re.match(r"(?is)^MERGE\s+INTO\s+([\w]+)", text)
    if not match:
        return None
    table = match.group(1).lower()
    # High-frequency maintenance/auth tables should not cause page-wide refreshes.
    if table in {"login_sessions", "auth_sessions", "owner_pin_attempts", "registration_status_checks",
                 "app_settings", "push_subscriptions", "notification_preferences"}:
        return None
    # WebRTC polling updates last_seen_at every few seconds. Broadcasting that
    # heartbeat as a global "calls" event makes every connected browser poll
    # again, which writes another heartbeat and creates a notification feedback
    # loop. Presence heartbeats are intentionally silent; state transitions and
    # actual signalling packets still publish normally.
    if table == "live_call_participants":
        heartbeat = re.match(
            r"(?is)^UPDATE\s+live_call_participants\s+SET\s+(.*?)\s+WHERE\b", text
        )
        if heartbeat:
            assignments = [part.strip() for part in heartbeat.group(1).split(",")]
            if len(assignments) == 1 and re.match(r"(?is)^last_seen_at\s*=", assignments[0]):
                return None
    if table.startswith("live_call"):
        return "calls"
    if table in {"direct_messages", "community_messages", "tutor_workspace_messages",
                 "group_messages", "duel_room_messages", "competition_room_messages",
                 "tutor_session_messages"}:
        return "chat"
    if table == "notifications":
        return "notifications"
    if table in {"courses", "lessons", "resources", "quizzes", "questions", "attempts",
                 "answers", "assignments", "assignment_submissions", "lesson_progress",
                 "course_versions", "media_items", "tutor_profiles"}:
        return "learning"
    if table in {"competitions", "competition_questions", "competition_entries", "duels", "duel_participants"}:
        return "competitions"
    if table == "user_presence":
        return "presence"
    if table == "tutor_session_presence":
        return "tutoring_presence"
    if table in {"tutor_workspace_members", "tutor_workspace_files", "tutor_workspaces"}:
        return "tutoring"
    if (table.startswith("tutor_session") or table.startswith("tutor_subscription") or
        table.startswith("tutor_monthly") or table.startswith("tutor_market") or
        table.startswith("tutor_request") or table.startswith("tutor_service") or
        table.startswith("student_tutor")):
        return "tutoring"
    if (table.startswith("token_payment") or table.startswith("cashout") or
        table.startswith("tutor_payout") or table.startswith("wallet") or
        table.startswith("platform_ledger") or table.startswith("token_ledger") or
        table.startswith("permanent_course_sales") or table.startswith("payment_records") or
        table.startswith("owner_transaction_controls")):
        return "commerce"
    if table in {"users", "groups_table", "group_members", "group_requests",
                 "admin_permissions", "admin_permission_profiles", "temporary_bans",
                 "owner_governance_audit", "disciplinary_cases", "trusted_tutors"}:
        return "accounts"
    if ("report" in table or "moderation" in table or "shared_media" in table or
        table.startswith("tutor_private_documents")):
        return "moderation"
    if table in {"activity_log", "announcements"}:
        return "operations"
    return "site"


def using_postgres() -> bool:
    return bool(os.environ.get("DATABASE_URL", "").strip())


class HybridRow:
    """Row with sqlite3.Row-like positional and named access."""
    __slots__ = ("_names", "_values", "_index")

    def __init__(self, names: Iterable[str], values: Iterable[Any]):
        self._names = tuple(names)
        self._values = tuple(values)
        self._index = {name: i for i, name in enumerate(self._names)}

    def __getitem__(self, key):
        if isinstance(key, str):
            return self._values[self._index[key]]
        return self._values[key]

    def __iter__(self):
        return iter(self._values)

    def __len__(self):
        return len(self._values)

    def keys(self):
        return list(self._names)

    def get(self, key, default=None):
        try:
            return self[key]
        except (KeyError, IndexError, TypeError):
            return default

    def __repr__(self):
        return f"HybridRow({dict(self)!r})"


class ResultCursor:
    """Small cursor result for synthetic SQLite compatibility commands."""
    def __init__(self, rows=(), names=(), rowcount=-1, lastrowid=None):
        self._rows = list(rows)
        self._names = tuple(names)
        self._offset = 0
        self.rowcount = rowcount
        self.lastrowid = lastrowid
        self.description = tuple((n, None, None, None, None, None, None) for n in self._names)

    def fetchone(self):
        if self._offset >= len(self._rows):
            return None
        row = self._rows[self._offset]
        self._offset += 1
        return row if isinstance(row, HybridRow) else HybridRow(self._names, row)

    def fetchall(self):
        result = [self.fetchone() for _ in range(self._offset, len(self._rows))]
        return result

    def fetchmany(self, size=1):
        return [self.fetchone() for _ in range(max(0, size)) if self._offset < len(self._rows)]

    def __iter__(self):
        while True:
            row = self.fetchone()
            if row is None:
                return
            yield row

    def close(self):
        return None


class PostgresCursor:
    def __init__(self, raw_cursor, *, pending_rows=(), lastrowid=None):
        self._cursor = raw_cursor
        self._pending = list(pending_rows)
        self.lastrowid = lastrowid
        self.rowcount = raw_cursor.rowcount
        self.description = raw_cursor.description
        self._names = tuple(col.name for col in raw_cursor.description) if raw_cursor.description else ()

    def _wrap(self, row):
        return None if row is None else HybridRow(self._names, row)

    def fetchone(self):
        if self._pending:
            return self._pending.pop(0)
        return self._wrap(self._cursor.fetchone())

    def fetchall(self):
        rows = self._pending
        self._pending = []
        if self.description:
            rows.extend(self._wrap(row) for row in self._cursor.fetchall())
        return rows

    def fetchmany(self, size=1):
        rows = []
        while self._pending and len(rows) < size:
            rows.append(self._pending.pop(0))
        if len(rows) < size and self.description:
            rows.extend(self._wrap(row) for row in self._cursor.fetchmany(size - len(rows)))
        return rows

    def __iter__(self):
        while True:
            row = self.fetchone()
            if row is None:
                return
            yield row

    def close(self):
        self._cursor.close()


class PostgreSQLConnection:
    """DB-API surface used by app.py, backed by psycopg 3."""
    def __init__(self, url: str, timeout: int = 15):
        try:
            import psycopg
        except ImportError as exc:
            raise sqlite3.OperationalError(
                "DATABASE_URL est défini mais le pilote PostgreSQL manque. Installe psycopg[binary]."
            ) from exc

        self._psycopg = psycopg
        self._url = url.replace("postgres://", "postgresql://", 1) if url.startswith("postgres://") else url
        try:
            self._conn = psycopg.connect(
                self._url,
                autocommit=True,
                connect_timeout=max(3, int(timeout)),
                application_name="campus-numerique",
            )
        except psycopg.Error as exc:
            raise sqlite3.OperationalError(f"Connexion PostgreSQL impossible: {exc}") from exc
        self._in_transaction = False
        self._write_locked = False
        self._last_insert_id = None
        self._row_factory = None
        self._tables_with_id: set[str] = set(_KNOWN_ID_TABLES)
        self._savepoint_ids = _SAVEPOINT_IDS

    @property
    def in_transaction(self):
        return self._in_transaction

    @property
    def row_factory(self):
        return self._row_factory

    @row_factory.setter
    def row_factory(self, value):
        # app.py sets sqlite3.Row on both backends; HybridRow already provides it.
        self._row_factory = value

    def _remember_table(self, statement: str):
        match = re.search(r"(?is)^\s*CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?(?:[\"`]?([a-zA-Z_][\w]*)[\"`]?)\s*\((.*)\)\s*;?\s*$", statement)
        if not match:
            return
        table, body = match.group(1).lower(), match.group(2)
        if re.search(r"(?i)(?:^|,)\s*id\s+INTEGER\s+PRIMARY\s+KEY\b", body):
            self._tables_with_id.add(table)
            _KNOWN_ID_TABLES.add(table)

    @staticmethod
    def _split_sql_script(script: str):
        """Split SQLite-style scripts without splitting quoted semicolons."""
        buffer = ""
        for line in script.splitlines(keepends=True):
            buffer += line
            if sqlite3.complete_statement(buffer):
                statement = buffer.strip()
                buffer = ""
                if statement:
                    yield statement
        if buffer.strip():
            yield buffer.strip()

    @staticmethod
    def _replace_placeholders(sql: str) -> str:
        """Replace ? bind markers with %s, ignoring quoted text and comments."""
        out = []
        i = 0
        state = "normal"
        while i < len(sql):
            ch = sql[i]
            nxt = sql[i + 1] if i + 1 < len(sql) else ""
            if state == "single":
                out.append(ch)
                if ch == "'":
                    if nxt == "'":
                        out.append(nxt); i += 1
                    else:
                        state = "normal"
            elif state == "double":
                out.append(ch)
                if ch == '"':
                    if nxt == '"':
                        out.append(nxt); i += 1
                    else:
                        state = "normal"
            elif state == "line_comment":
                out.append(ch)
                if ch == "\n": state = "normal"
            elif state == "block_comment":
                out.append(ch)
                if ch == "*" and nxt == "/":
                    out.append(nxt); i += 1; state = "normal"
            else:
                if ch == "'": state = "single"; out.append(ch)
                elif ch == '"': state = "double"; out.append(ch)
                elif ch == "-" and nxt == "-": state = "line_comment"; out.extend((ch, nxt)); i += 1
                elif ch == "/" and nxt == "*": state = "block_comment"; out.extend((ch, nxt)); i += 1
                elif ch == "?": out.append(_BIND_TOKEN)
                else: out.append(ch)
            i += 1
        return "".join(out)

    def _translate_sql(self, sql: str, *, returning: bool = True):
        statement = sql.strip()
        if not statement:
            return statement, False
        self._remember_table(statement)
        statement = re.sub(r"(?i)\b(id)\s+INTEGER\s+PRIMARY\s+KEY\b", r"\1 SERIAL PRIMARY KEY", statement)
        statement = re.sub(r"(?i)\s+COLLATE\s+NOCASE\b", "", statement)
        statement = re.sub(r"(?i)\bLIKE\b", "ILIKE", statement)

        ignore_insert = bool(re.match(r"(?is)^INSERT\s+OR\s+IGNORE\s+INTO\b", statement))
        if ignore_insert:
            statement = re.sub(r"(?is)^INSERT\s+OR\s+IGNORE\s+INTO\b", "INSERT INTO", statement, count=1)
            if not re.search(r"(?i)\bON\s+CONFLICT\b", statement):
                statement = statement.rstrip().rstrip(";") + " ON CONFLICT DO NOTHING"

        replace_insert = bool(re.match(r"(?is)^INSERT\s+OR\s+REPLACE\s+INTO\s+answers\b", statement))
        if replace_insert:
            statement = re.sub(r"(?is)^INSERT\s+OR\s+REPLACE\s+INTO\b", "INSERT INTO", statement, count=1)
            statement = statement.rstrip().rstrip(";") + (
                " ON CONFLICT (attempt_id, question_id) DO UPDATE SET "
                "response=EXCLUDED.response, is_correct=EXCLUDED.is_correct, "
                "points_awarded=EXCLUDED.points_awarded"
            )

        # Every SQLite INTEGER PRIMARY KEY named id is converted to SERIAL. Keep
        # lastrowid semantics by appending RETURNING id only for those tables.
        table_match = re.match(r"(?is)^INSERT\s+INTO\s+([a-zA-Z_][\w]*)\b", statement)
        added_returning = False
        if (returning and table_match and table_match.group(1).lower() in self._tables_with_id
                and not re.search(r"(?i)\bRETURNING\b", statement)):
            statement = statement.rstrip().rstrip(";") + " RETURNING id"
            added_returning = True

        # psycopg treats % as a bind marker when parameters are present. Escape
        # SQL literal percent signs before ? placeholders are translated.
        statement = self._replace_placeholders(statement)
        return statement, added_returning

    @staticmethod
    def _as_sqlite_error(exc):
        name = exc.__class__.__name__
        message = str(exc)
        if name in {"UniqueViolation", "ForeignKeyViolation", "CheckViolation", "NotNullViolation", "ExclusionViolation", "IntegrityError"}:
            return sqlite3.IntegrityError(message)
        if name in {"OperationalError", "InterfaceError", "ConnectionTimeout"}:
            return sqlite3.OperationalError(message)
        if name in {"ProgrammingError", "SyntaxError", "UndefinedTable", "UndefinedColumn", "DatatypeMismatch"}:
            return sqlite3.ProgrammingError(message)
        return sqlite3.DatabaseError(message)

    def _execute_raw(self, sql, params=None):
        cursor = self._conn.cursor()
        if params is None:
            cursor.execute(sql)
        else:
            cursor.execute(sql, params)
        return cursor

    def _notify_live_change(self, topic):
        """Notify active SSE subscribers only after commit; never fail the business write if notify fails."""
        if not topic:
            return
        savepoint = f"campus_live_notify_{next(self._savepoint_ids)}"
        try:
            self._execute_raw(f"SAVEPOINT {savepoint}")
            cursor = self._execute_raw("SELECT pg_notify('campus_live_changes', %s)", (str(topic)[:80],))
            cursor.close()
            self._execute_raw(f"RELEASE SAVEPOINT {savepoint}")
        except self._psycopg.Error:
            # A notification transport failure should not roll back the actual data mutation.
            try:
                self._execute_raw(f"ROLLBACK TO SAVEPOINT {savepoint}")
                self._execute_raw(f"RELEASE SAVEPOINT {savepoint}")
            except self._psycopg.Error:
                pass

    def _pragma_table_info(self, table: str):
        if not re.fullmatch(r"[A-Za-z_][\w]*", table):
            raise sqlite3.OperationalError("Nom de table invalide dans PRAGMA table_info")
        query = """
            SELECT c.ordinal_position - 1 AS cid, c.column_name AS name,
                   c.data_type AS type,
                   CASE WHEN c.is_nullable = 'NO' THEN 1 ELSE 0 END AS notnull,
                   c.column_default AS dflt_value,
                   CASE WHEN tc.constraint_type = 'PRIMARY KEY' THEN 1 ELSE 0 END AS pk
            FROM information_schema.columns c
            LEFT JOIN information_schema.key_column_usage kcu
              ON kcu.table_schema = c.table_schema AND kcu.table_name = c.table_name
             AND kcu.column_name = c.column_name
            LEFT JOIN information_schema.table_constraints tc
              ON tc.constraint_schema = kcu.constraint_schema AND tc.constraint_name = kcu.constraint_name
             AND tc.table_name = kcu.table_name AND tc.constraint_type = 'PRIMARY KEY'
            WHERE c.table_schema = current_schema() AND c.table_name = %s
            ORDER BY c.ordinal_position
        """
        try:
            cur = self._execute_raw(query, (table.lower(),))
            rows = [HybridRow([d.name for d in cur.description], row) for row in cur.fetchall()]
            names = ("cid", "name", "type", "notnull", "dflt_value", "pk")
            return ResultCursor(rows, names, len(rows))
        except self._psycopg.Error as exc:
            raise self._as_sqlite_error(exc) from exc

    def execute(self, sql: str, parameters=None):
        statement = str(sql).strip()
        pragma = re.match(r"(?is)^PRAGMA\s+table_info\s*\(\s*['\"]?([\w]+)['\"]?\s*\)\s*;?$", statement)
        if pragma:
            return self._pragma_table_info(pragma.group(1))
        if re.match(r"(?is)^PRAGMA\s+(?:foreign_keys|busy_timeout)\b", statement):
            return ResultCursor()
        if re.match(r"(?is)^SELECT\s+last_insert_rowid\s*\(\s*\)\s*;?$", statement):
            return ResultCursor([(self._last_insert_id,)], ("last_insert_rowid()",), 1)
        if re.match(r"(?is)^BEGIN\s+IMMEDIATE\s*;?$", statement):
            try:
                if not self._in_transaction:
                    self._execute_raw("BEGIN")
                    self._in_transaction = True
                if not self._write_locked:
                    self._execute_raw("LOCK TABLE users IN SHARE ROW EXCLUSIVE MODE")
                    self._write_locked = True
                return ResultCursor()
            except self._psycopg.Error as exc:
                raise self._as_sqlite_error(exc) from exc
        if re.match(r"(?is)^BEGIN\s*;?$", statement):
            if not self._in_transaction:
                try:
                    self._execute_raw("BEGIN")
                    self._in_transaction = True
                    self._write_locked = False
                except self._psycopg.Error as exc:
                    raise self._as_sqlite_error(exc) from exc
            return ResultCursor()

        write_statement = bool(re.match(r"(?is)^(INSERT|UPDATE|DELETE|REPLACE|MERGE)\b", statement))
        if write_statement and not self._in_transaction:
            try:
                self._execute_raw("BEGIN")
                self._in_transaction = True
                self._write_locked = False
            except self._psycopg.Error as exc:
                raise self._as_sqlite_error(exc) from exc

        savepoint = None
        if self._in_transaction:
            savepoint = f"campus_sp_{next(self._savepoint_ids)}"
            try:
                self._execute_raw(f"SAVEPOINT {savepoint}")
            except self._psycopg.Error as exc:
                raise self._as_sqlite_error(exc) from exc

        translated, added_returning = self._translate_sql(statement, returning=True)
        # Percent handling is only needed when psycopg receives bind parameters.
        params = parameters
        if params is not None and len(params) == 0:
            params = None
        if params is not None:
            translated = translated.replace("%", "%%")
        translated = translated.replace(_BIND_TOKEN, "%s")
        try:
            raw_cursor = self._execute_raw(translated, params)
            pending_rows = []
            lastrowid = None
            if added_returning:
                row = raw_cursor.fetchone()
                if row is not None:
                    lastrowid = row[0]
                    self._last_insert_id = lastrowid
                    names = [d.name for d in raw_cursor.description] if raw_cursor.description else ["id"]
                    pending_rows.append(HybridRow(names, row))
            if write_statement:
                self._notify_live_change(_live_topic_for_statement(statement))
            if savepoint:
                self._execute_raw(f"RELEASE SAVEPOINT {savepoint}")
            return PostgresCursor(raw_cursor, pending_rows=pending_rows, lastrowid=lastrowid)
        except self._psycopg.Error as exc:
            try:
                if savepoint:
                    self._execute_raw(f"ROLLBACK TO SAVEPOINT {savepoint}")
                    self._execute_raw(f"RELEASE SAVEPOINT {savepoint}")
            except self._psycopg.Error:
                # A connection-level failure may prevent savepoint recovery.
                self._in_transaction = False
                self._write_locked = False
            raise self._as_sqlite_error(exc) from exc

    def executemany(self, sql: str, seq_of_parameters):
        statement = str(sql).strip()
        write_statement = bool(re.match(r"(?is)^(INSERT|UPDATE|DELETE|REPLACE|MERGE|INSERT\s+OR\s+IGNORE)\b", statement))
        if write_statement and not self._in_transaction:
            try:
                self._execute_raw("BEGIN")
                self._in_transaction = True
            except self._psycopg.Error as exc:
                raise self._as_sqlite_error(exc) from exc
        savepoint = None
        if self._in_transaction:
            savepoint = f"campus_sp_{next(self._savepoint_ids)}"
            self._execute_raw(f"SAVEPOINT {savepoint}")
        translated, _ = self._translate_sql(statement, returning=False)
        # Percent literals are escaped per execution when parameters exist.
        try:
            cur = self._conn.cursor()
            params_list = list(seq_of_parameters)
            if params_list:
                translated = translated.replace("%", "%%")
            translated = translated.replace(_BIND_TOKEN, "%s")
            cur.executemany(translated, params_list)
            if write_statement:
                self._notify_live_change(_live_topic_for_statement(statement))
            if savepoint:
                self._execute_raw(f"RELEASE SAVEPOINT {savepoint}")
            return PostgresCursor(cur)
        except self._psycopg.Error as exc:
            try:
                if savepoint:
                    self._execute_raw(f"ROLLBACK TO SAVEPOINT {savepoint}")
                    self._execute_raw(f"RELEASE SAVEPOINT {savepoint}")
            except self._psycopg.Error:
                self._in_transaction = False
            raise self._as_sqlite_error(exc) from exc

    def executescript(self, script: str):
        last = ResultCursor()
        for statement in self._split_sql_script(script):
            last = self.execute(statement)
        return last

    def commit(self):
        if not self._in_transaction:
            return None
        try:
            self._execute_raw("COMMIT")
        except self._psycopg.Error as exc:
            raise self._as_sqlite_error(exc) from exc
        finally:
            self._in_transaction = False
            self._write_locked = False
        return None

    def rollback(self):
        if not self._in_transaction:
            return None
        try:
            self._execute_raw("ROLLBACK")
        except self._psycopg.Error as exc:
            raise self._as_sqlite_error(exc) from exc
        finally:
            self._in_transaction = False
            self._write_locked = False
        return None

    def close(self):
        try:
            if self._in_transaction:
                self.rollback()
        finally:
            self._conn.close()


def connect_database(path, timeout=15):
    """Return a sqlite3 connection locally or PostgreSQL connection on Render."""
    url = os.environ.get("DATABASE_URL", "").strip()
    if url:
        return PostgreSQLConnection(url, timeout=timeout)
    conn = sqlite3.connect(path, timeout=timeout)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=15000")
    return conn
