"""SQLite storage for queues, jobs, tasks and remembered interpreters."""

import importlib.resources
import json
import sqlite3
import time
from collections.abc import Generator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Self

from ..adapters import Adapter
from ..config import spec_from_json, spec_to_json
from ..core import (
    ConfigError,
    FrameRange,
    JobRecord,
    JobSpec,
    OnDone,
    OnFailure,
    QueueRecord,
    State,
    TaskKind,
    TaskRecord,
)

SCHEMA_VERSION = 3  # bump when schema.sql changes, and add a step to MIGRATIONS
MIGRATIONS = {
    1: "ALTER TABLE tasks ADD COLUMN patch TEXT;",
    2: "ALTER TABLE queues ADD COLUMN on_done TEXT NOT NULL DEFAULT 'running';",
}
"""The SQL that upgrades a database from each old version to the next one."""
CONTINUE_REASON = "Continues from its partial output"
"""The reason of a stopped video task in a job that waits to continue."""


class Store:
    def __init__(self, path: Path, adapters: Mapping[str, Adapter]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)

        self._db = sqlite3.connect(path, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA foreign_keys = ON")
        self._adapters = adapters

        if (version := int(self._db.execute("PRAGMA user_version").fetchone()[0])) == 0:
            schema = importlib.resources.files(__package__).joinpath("schema.sql").read_text(encoding="utf-8")
            self._db.executescript(f"BEGIN; {schema} PRAGMA user_version = {SCHEMA_VERSION}; COMMIT;")
        elif version in MIGRATIONS:
            steps = "".join(MIGRATIONS[step] for step in range(version, SCHEMA_VERSION))
            self._db.executescript(f"BEGIN; {steps} PRAGMA user_version = {SCHEMA_VERSION}; COMMIT;")
        elif version != SCHEMA_VERSION:
            raise RuntimeError(f"Unsupported database version {version} (expected {SCHEMA_VERSION})")

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def close(self) -> None:
        self._db.close()

    def ensure_queue(
        self,
        name: str,
        *,
        on_failure: OnFailure,
        on_done: OnDone = OnDone.RUNNING,
        concurrency: int = 1,
    ) -> QueueRecord:
        self._db.execute(
            "INSERT OR IGNORE INTO queues (name, concurrency, on_failure, on_done) VALUES (?, ?, ?, ?)",
            (name, concurrency, str(on_failure), str(on_done)),
        )
        queue = self.get_queue(name)
        assert queue is not None
        return queue

    def get_queue(self, name: str) -> QueueRecord | None:
        row = self._db.execute("SELECT * FROM queues WHERE name = ?", (name,)).fetchone()
        return None if row is None else self._queue(row)

    def list_queues(self) -> list[QueueRecord]:
        return [self._queue(row) for row in self._db.execute("SELECT * FROM queues ORDER BY name")]

    def update_queue(
        self,
        name: str,
        *,
        concurrency: int | None = None,
        on_failure: OnFailure | None = None,
        on_done: OnDone | None = None,
        paused: bool | None = None,
    ) -> None:
        if concurrency is not None:
            if concurrency < 1:
                raise ValueError("concurrency must be at least 1")
            self._db.execute("UPDATE queues SET concurrency = ? WHERE name = ?", (concurrency, name))
        if on_failure is not None:
            self._db.execute("UPDATE queues SET on_failure = ? WHERE name = ?", (str(on_failure), name))
        if on_done is not None:
            self._db.execute("UPDATE queues SET on_done = ? WHERE name = ?", (str(on_done), name))
        if paused is not None:
            self._db.execute("UPDATE queues SET paused = ? WHERE name = ?", (int(paused), name))

    def delete_queue(self, name: str) -> None:
        """Delete a queue that has no jobs. The ``default`` queue cannot be deleted."""
        if name == "default":
            raise ValueError("the default queue cannot be deleted")
        try:
            deleted = self._db.execute("DELETE FROM queues WHERE name = ?", (name,)).rowcount
        except sqlite3.IntegrityError:  # jobs.queue still points to this queue
            raise ValueError(f"queue {name!r} still has jobs, remove them first") from None
        if deleted == 0:
            raise ValueError(f"queue {name!r} does not exist")

    def add_job(self, queue: str, spec: JobSpec, tasks: Sequence[tuple[TaskKind, str]]) -> int:
        with self._transaction():
            position = int(self._db.execute("SELECT COALESCE(MAX(position), 0) + 1 FROM jobs").fetchone()[0])
            job_id = int(
                self._db.execute(
                    "INSERT INTO jobs (queue, position, spec, state, created) VALUES (?, ?, ?, ?, ?) RETURNING id",
                    (queue, position, spec_to_json(spec), str(State.PENDING), time.time()),
                ).fetchone()[0]
            )
            self._insert_tasks(job_id, tasks)
        return job_id

    def get_job(self, job_id: int) -> JobRecord | None:
        row = self._db.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        return None if row is None else self._job(row)

    def list_jobs(self, queue: str | None = None) -> list[JobRecord]:
        if queue is None:
            rows = self._db.execute("SELECT * FROM jobs ORDER BY position")
        else:
            rows = self._db.execute("SELECT * FROM jobs WHERE queue = ? ORDER BY position", (queue,))
        return [self._job(row) for row in rows]

    def pending_jobs(self, queue: str) -> list[JobRecord]:
        rows = self._db.execute(
            "SELECT * FROM jobs WHERE queue = ? AND state = ? ORDER BY position", (queue, str(State.PENDING))
        )
        jobs = [self._job(row) for row in rows]
        return [job for job in jobs if job.state == State.PENDING]  # unreadable jobs come back failed

    def set_job_state(self, job_id: int, state: State, reason: str | None = None) -> None:
        self._db.execute("UPDATE jobs SET state = ?, reason = ? WHERE id = ?", (str(state), reason, job_id))

    def move_job(self, job_id: int, offset: int) -> bool:
        """
        Swap a job with its neighbor in the same queue (-1 = earlier, +1 = later).

        Returns False if the job is already first or last.
        """
        job = self._db.execute("SELECT queue, position FROM jobs WHERE id = ?", (job_id,)).fetchone()
        if job is None:
            return False
        order = "DESC" if offset < 0 else "ASC"
        compare = "<" if offset < 0 else ">"
        neighbor = self._db.execute(
            f"SELECT id, position FROM jobs WHERE queue = ? AND position {compare} ? ORDER BY position {order} LIMIT 1",
            (job["queue"], job["position"]),
        ).fetchone()
        if neighbor is None:
            return False
        with self._transaction():
            self._db.execute("UPDATE jobs SET position = ? WHERE id = ?", (neighbor["position"], job_id))
            self._db.execute("UPDATE jobs SET position = ? WHERE id = ?", (job["position"], neighbor["id"]))
        return True

    def update_job(self, job_id: int, queue: str, spec: JobSpec, tasks: Sequence[tuple[TaskKind, str]]) -> None:
        """Replace a job's spec, queue and tasks. The job becomes pending; all tasks run again."""
        with self._transaction():
            self._db.execute(
                "UPDATE jobs SET queue = ?, spec = ?, state = ?, reason = NULL WHERE id = ?",
                (queue, spec_to_json(spec), str(State.PENDING), job_id),
            )
            self._db.execute("DELETE FROM tasks WHERE job_id = ?", (job_id,))
            self._insert_tasks(job_id, tasks)

    def delete_job(self, job_id: int) -> None:
        """Remove a job and its tasks. Callers must not delete a running job."""
        self._db.execute("DELETE FROM jobs WHERE id = ?", (job_id,))

    def reset_for_retry(self, job_id: int) -> None:
        """
        Make a finished job pending again. Done tasks stay done and are skipped.
        A video task with a patch keeps it, so the patch runs again.
        """
        with self._transaction():
            self._db.execute("UPDATE jobs SET state = ?, reason = NULL WHERE id = ?", (str(State.PENDING), job_id))
            self._db.execute(
                "UPDATE tasks SET state = ?, reason = NULL WHERE job_id = ? AND state != ?",
                (str(State.PENDING), job_id, str(State.DONE)),
            )
            self._set_patch_reasons(job_id)

    def reset_for_continue(self, job_id: int) -> None:
        """
        Make a finished job pending again, like ``reset_for_retry``.
        Stopped video tasks keep their state: in a pending job, it means "continue from the partial output".
        A video task with a patch becomes pending instead, so the patch runs again.
        """
        done, pending, video = str(State.DONE), str(State.PENDING), str(TaskKind.VIDEO)
        stopped = (str(State.CANCELLED), str(State.FAILED))
        with self._transaction():
            self._db.execute("UPDATE jobs SET state = ?, reason = NULL WHERE id = ?", (pending, job_id))
            self._db.execute(
                "UPDATE tasks SET reason = ? WHERE job_id = ? AND kind = ? AND state IN (?, ?) AND patch IS NULL",
                (CONTINUE_REASON, job_id, video, *stopped),
            )
            self._db.execute(
                "UPDATE tasks SET state = ?, reason = NULL WHERE job_id = ? AND state != ?"
                " AND NOT (kind = ? AND state IN (?, ?) AND patch IS NULL)",
                (pending, job_id, done, video, *stopped),
            )
            self._set_patch_reasons(job_id)

    def reset_for_patch(self, job_id: int, video: Sequence[int], ranges: Sequence[FrameRange]) -> None:
        """
        Make a job pending again, to encode ``ranges`` of the ``video`` tasks once more.
        Done audio tasks stay done. The other tasks, like the mux, run again.
        """
        pending, done, audio = str(State.PENDING), str(State.DONE), str(TaskKind.AUDIO)
        patch = json.dumps([list(frames) for frames in ranges])

        with self._transaction():
            self._db.execute("UPDATE jobs SET state = ?, reason = NULL WHERE id = ?", (pending, job_id))
            self._db.execute(
                "UPDATE tasks SET state = ?, reason = NULL WHERE job_id = ? AND NOT (kind = ? AND state = ?)",
                (pending, job_id, audio, done),
            )
            self._db.executemany(
                "UPDATE tasks SET patch = ? WHERE job_id = ? AND idx = ?",
                [(patch, job_id, index) for index in video],
            )
            self._set_patch_reasons(job_id)

    def clear_patch(self, job_id: int, index: int) -> None:
        self._db.execute("UPDATE tasks SET patch = NULL WHERE job_id = ? AND idx = ?", (job_id, index))

    def recover_interrupted(self) -> int:
        """
        Make jobs left running by a crash pending again.
        Returns how many.

        Done tasks stay done, so each job resumes at the interrupted task.
        """
        pending, running = str(State.PENDING), str(State.RUNNING)
        reason = "Resumed: Kazé stopped unexpectedly while the job was running"
        with self._transaction():
            count = self._db.execute(
                "UPDATE jobs SET state = ?, reason = ? WHERE state = ?", (pending, reason, running)
            ).rowcount
            self._db.execute("UPDATE tasks SET state = ?, reason = NULL WHERE state = ?", (pending, running))
        return count

    # Tasks
    def tasks(self, job_id: int) -> list[TaskRecord]:
        rows = self._db.execute("SELECT * FROM tasks WHERE job_id = ? ORDER BY idx", (job_id,))
        return [
            TaskRecord(
                job_id=int(row["job_id"]),
                index=int(row["idx"]),
                kind=TaskKind(str(row["kind"])),
                label=str(row["label"]),
                state=State(str(row["state"])),
                reason=None if row["reason"] is None else str(row["reason"]),
                patch=_ranges(row["patch"]),
            )
            for row in rows
        ]

    def set_task_state(self, job_id: int, index: int, state: State, reason: str | None = None) -> None:
        self._db.execute(
            "UPDATE tasks SET state = ?, reason = ? WHERE job_id = ? AND idx = ?", (str(state), reason, job_id, index)
        )

    # Interpreters
    def interpreter_for(self, folder: Path) -> Path | None:
        row = self._db.execute("SELECT python FROM interpreters WHERE folder = ?", (str(folder),)).fetchone()
        return None if row is None else Path(str(row["python"]))

    def remember_interpreter(self, folder: Path, python: Path) -> None:
        self._db.execute(
            "INSERT INTO interpreters (folder, python) VALUES (?, ?) "
            "ON CONFLICT (folder) DO UPDATE SET python = excluded.python",
            (str(folder), str(python)),
        )

    @staticmethod
    def _queue(row: sqlite3.Row) -> QueueRecord:
        return QueueRecord(
            name=str(row["name"]),
            concurrency=int(row["concurrency"]),
            on_failure=OnFailure(str(row["on_failure"])),
            on_done=OnDone(str(row["on_done"])),
            paused=bool(row["paused"]),
        )

    @contextmanager
    def _transaction(self) -> Generator[None]:
        self._db.execute("BEGIN")
        try:
            yield
        except BaseException:
            self._db.execute("ROLLBACK")
            raise
        self._db.execute("COMMIT")

    # Jobs

    def _job(self, row: sqlite3.Row) -> JobRecord:
        state = State(str(row["state"]))
        reason = None if row["reason"] is None else str(row["reason"])
        try:
            spec = spec_from_json(str(row["spec"]), self._adapters)
        except (ConfigError, ValueError) as error:
            # For example, a tool that this version no longer knows. Show the job as
            # failed, so it can be removed, instead of breaking every job list.
            spec = JobSpec(name="(unreadable job)", script=Path(), tracks=())
            state, reason = State.FAILED, f"Cannot read this job: {error}"
        return JobRecord(id=int(row["id"]), queue=str(row["queue"]), spec=spec, state=state, reason=reason)

    def _insert_tasks(self, job_id: int, tasks: Sequence[tuple[TaskKind, str]]) -> None:
        self._db.executemany(
            "INSERT INTO tasks (job_id, idx, kind, label, state) VALUES (?, ?, ?, ?, ?)",
            [(job_id, index, str(kind), label, str(State.PENDING)) for index, (kind, label) in enumerate(tasks)],
        )

    def _set_patch_reasons(self, job_id: int) -> None:
        rows = self._db.execute(
            "SELECT idx, patch FROM tasks WHERE job_id = ? AND state = ? AND patch IS NOT NULL",
            (job_id, str(State.PENDING)),
        ).fetchall()
        self._db.executemany(
            "UPDATE tasks SET reason = ? WHERE job_id = ? AND idx = ?",
            [(patch_reason(_ranges(row["patch"])), job_id, int(row["idx"])) for row in rows],
        )


def patch_reason(ranges: Sequence[FrameRange]) -> str:
    return f"Patches frames {', '.join(map(str, ranges))}"


def _ranges(value: object) -> tuple[FrameRange, ...]:
    if value is None:
        return ()
    return tuple(FrameRange(int(start), int(end)) for start, end in json.loads(str(value)))
