"""Small durable job queue used by the workflow experiment.

This is intentionally boring: SQLite stores the queue state, while the
existing JSON files store the workflow manifest and checkpoints.  It gives us
the same important boundary we need before adding a production queue backend:
enqueue, claim, retry, recovery, and idempotent deduplication.
"""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
import sqlite3
from contextlib import contextmanager
from threading import Lock
from uuid import UUID


def _now():
    return datetime.now(UTC)


def _iso(value):
    return value.astimezone(UTC).isoformat()


@dataclass(frozen=True)
class Job:
    run_id: UUID
    status: str
    attempts: int
    next_attempt_at: datetime
    last_error: str | None


class DurableRunStore:
    """A single-process-friendly durable queue with restart recovery."""

    def __init__(self, path, lease_seconds=60):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.lease_seconds = lease_seconds
        self._lock = Lock()
        self._initialize()

    @contextmanager
    def _connect(self):
        connection = sqlite3.connect(self.path, timeout=30, isolation_level=None)
        connection.row_factory = sqlite3.Row
        try:
            yield connection
        finally:
            connection.close()

    def _initialize(self):
        with self._connect() as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS workflow_jobs (
                    run_id TEXT PRIMARY KEY,
                    status TEXT NOT NULL,
                    attempts INTEGER NOT NULL DEFAULT 0,
                    next_attempt_at TEXT NOT NULL,
                    lease_until TEXT,
                    last_error TEXT,
                    updated_at TEXT NOT NULL
                )
                """
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS workflow_jobs_ready "
                "ON workflow_jobs(status, next_attempt_at)"
            )

    def enqueue(self, run_id):
        now = _now()
        with self._lock, self._connect() as connection:
            connection.execute(
                """
                INSERT INTO workflow_jobs
                    (run_id, status, attempts, next_attempt_at, updated_at)
                VALUES (?, 'queued', 0, ?, ?)
                ON CONFLICT(run_id) DO NOTHING
                """,
                (str(run_id), _iso(now), _iso(now)),
            )

    def recover_stale(self):
        """Make jobs from a process that died eligible for another worker."""
        now = _now()
        with self._lock, self._connect() as connection:
            connection.execute(
                """
                UPDATE workflow_jobs
                SET status = 'queued', lease_until = NULL, next_attempt_at = ?, updated_at = ?
                WHERE status = 'running' AND lease_until IS NOT NULL AND lease_until <= ?
                """,
                (_iso(now), _iso(now), _iso(now)),
            )

    def claim(self, run_id=None):
        now = _now()
        with self._lock, self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            if run_id is None:
                row = connection.execute(
                    """
                    SELECT * FROM workflow_jobs
                    WHERE status = 'queued' AND next_attempt_at <= ?
                    ORDER BY next_attempt_at, updated_at
                    LIMIT 1
                    """,
                    (_iso(now),),
                ).fetchone()
            else:
                row = connection.execute(
                    """
                    SELECT * FROM workflow_jobs
                    WHERE run_id = ? AND status = 'queued' AND next_attempt_at <= ?
                    """,
                    (str(run_id), _iso(now)),
                ).fetchone()
            if row is None:
                connection.execute("COMMIT")
                return None
            lease_until = now + timedelta(seconds=self.lease_seconds)
            connection.execute(
                """
                UPDATE workflow_jobs
                SET status = 'running', attempts = attempts + 1,
                    lease_until = ?, updated_at = ?
                WHERE run_id = ?
                """,
                (_iso(lease_until), _iso(now), row["run_id"]),
            )
            connection.execute("COMMIT")
            return Job(UUID(row["run_id"]), "running", row["attempts"] + 1,
                       now, row["last_error"])

    def touch(self, run_id):
        lease_until = _now() + timedelta(seconds=self.lease_seconds)
        with self._lock, self._connect() as connection:
            connection.execute(
                "UPDATE workflow_jobs SET lease_until = ?, updated_at = ? WHERE run_id = ? AND status = 'running'",
                (_iso(lease_until), _iso(_now()), str(run_id)),
            )

    def retry(self, run_id, error, delay_seconds):
        next_attempt = _now() + timedelta(seconds=max(0, delay_seconds))
        with self._lock, self._connect() as connection:
            connection.execute(
                """
                UPDATE workflow_jobs
                SET status = 'queued', lease_until = NULL, next_attempt_at = ?,
                    last_error = ?, updated_at = ?
                WHERE run_id = ?
                """,
                (_iso(next_attempt), str(error)[:500], _iso(_now()), str(run_id)),
            )

    def complete(self, run_id):
        with self._lock, self._connect() as connection:
            connection.execute(
                "UPDATE workflow_jobs SET status = 'completed', lease_until = NULL, updated_at = ? WHERE run_id = ?",
                (_iso(_now()), str(run_id)),
            )

    def fail(self, run_id, error):
        with self._lock, self._connect() as connection:
            connection.execute(
                """
                UPDATE workflow_jobs
                SET status = 'failed', lease_until = NULL, last_error = ?, updated_at = ?
                WHERE run_id = ?
                """,
                (str(error)[:500], _iso(_now()), str(run_id)),
            )

    def get(self, run_id):
        with self._lock, self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM workflow_jobs WHERE run_id = ?", (str(run_id),)
            ).fetchone()
        if row is None:
            return None
        return Job(UUID(row["run_id"]), row["status"], row["attempts"],
                   datetime.fromisoformat(row["next_attempt_at"]), row["last_error"])
