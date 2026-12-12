from __future__ import annotations

import contextlib
import sqlite3
from pathlib import Path

import pytest

from kazesynth.adapters import ADAPTERS
from kazesynth.core.model import (
    EncoderSettings,
    FrameRange,
    JobSpec,
    OnDone,
    OnFailure,
    QueueRecord,
    State,
    TaskKind,
    TrackSpec,
)
from kazesynth.store import CONTINUE_REASON, SCHEMA_VERSION, Store

SPEC = JobSpec(
    name="job",
    script=Path("/scripts/a.vpy").resolve(),
    tracks=(TrackSpec(node=0, encoder=EncoderSettings(tool="x265"), output=Path("/out/a.hevc").resolve()),),
)
TASKS = [(TaskKind.VIDEO, "node 0"), (TaskKind.MUX, "mux")]


@pytest.fixture
def store(tmp_path: Path) -> Store:
    return Store(tmp_path / "db" / "kazesynth.db", ADAPTERS)


def test_queues(store: Store) -> None:
    queue = store.ensure_queue("main", on_failure=OnFailure.STOP)
    assert queue == QueueRecord("main", 1, OnFailure.STOP, OnDone.RUNNING, paused=False)
    assert store.ensure_queue("night", on_failure=OnFailure.STOP, on_done=OnDone.PAUSED).on_done is OnDone.PAUSED

    store.ensure_queue("main", on_failure=OnFailure.CONTINUE, on_done=OnDone.PAUSED)
    assert store.get_queue("main") == queue, "ensure_queue does not change an existing queue"

    store.update_queue("main", concurrency=3, on_failure=OnFailure.CONTINUE, on_done=OnDone.PAUSED, paused=True)
    assert store.get_queue("main") == QueueRecord("main", 3, OnFailure.CONTINUE, OnDone.PAUSED, paused=True)

    with pytest.raises(ValueError, match="at least 1"):
        store.update_queue("main", concurrency=0)


def test_delete_queue(store: Store) -> None:
    store.ensure_queue("default", on_failure=OnFailure.STOP)
    store.ensure_queue("night", on_failure=OnFailure.STOP)
    job_id = store.add_job("night", SPEC, TASKS)

    with pytest.raises(ValueError, match="still has jobs"):
        store.delete_queue("night")
    assert store.get_queue("night") is not None

    store.set_job_state(job_id, State.DONE)
    with pytest.raises(ValueError, match="still has jobs"):
        store.delete_queue("night")  # finished jobs count too

    store.delete_job(job_id)
    store.delete_queue("night")
    assert store.get_queue("night") is None

    with pytest.raises(ValueError, match="does not exist"):
        store.delete_queue("night")
    with pytest.raises(ValueError, match="default queue"):
        store.delete_queue("default")
    assert store.get_queue("default") is not None


def test_jobs_and_tasks(store: Store) -> None:
    store.ensure_queue("main", on_failure=OnFailure.STOP)
    first = store.add_job("main", SPEC, TASKS)
    second = store.add_job("main", SPEC, TASKS)

    job = store.get_job(first)
    assert job is not None
    assert (job.spec, job.state, job.queue) == (SPEC, State.PENDING, "main")
    assert [j.id for j in store.pending_jobs("main")] == [first, second]
    assert [(t.kind, t.label, t.state) for t in store.tasks(first)] == [
        (TaskKind.VIDEO, "node 0", State.PENDING),
        (TaskKind.MUX, "mux", State.PENDING),
    ]

    store.set_job_state(first, State.RUNNING)
    assert [j.id for j in store.pending_jobs("main")] == [second]


def test_unreadable_job_shows_as_failed(tmp_path: Path) -> None:
    path = tmp_path / "kazesynth.db"
    old = Store(path, ADAPTERS)
    old.ensure_queue("main", on_failure=OnFailure.STOP)
    job_id = old.add_job("main", SPEC, TASKS)
    old.close()

    # A later version that no longer knows x265.
    store = Store(path, {name: adapter for name, adapter in ADAPTERS.items() if name != "x265"})
    job = store.get_job(job_id)
    assert job is not None
    assert job.state == State.FAILED
    assert job.reason is not None
    assert "x265" in job.reason
    assert [j.id for j in store.list_jobs()] == [job_id]
    assert store.pending_jobs("main") == [], "the scheduler must not start it"
    store.delete_job(job_id)
    assert store.get_job(job_id) is None
    store.close()


def test_retry_keeps_done_tasks(store: Store) -> None:
    store.ensure_queue("main", on_failure=OnFailure.STOP)
    job_id = store.add_job("main", SPEC, TASKS)
    store.set_task_state(job_id, 0, State.DONE)
    store.set_task_state(job_id, 1, State.FAILED, "boom")
    store.set_job_state(job_id, State.FAILED, "boom")

    store.reset_for_retry(job_id)
    job = store.get_job(job_id)
    assert job is not None
    assert (job.state, job.reason) == (State.PENDING, None)
    assert [(t.state, t.reason) for t in store.tasks(job_id)] == [(State.DONE, None), (State.PENDING, None)]


def test_continue_keeps_stopped_video_tasks(store: Store) -> None:
    tasks = [(TaskKind.AUDIO, "audio"), (TaskKind.VIDEO, "v1"), (TaskKind.VIDEO, "v2"), (TaskKind.MUX, "mux")]
    store.ensure_queue("main", on_failure=OnFailure.STOP)
    job_id = store.add_job("main", SPEC, tasks)
    store.set_task_state(job_id, 0, State.CANCELLED, "Stopped by the user")
    store.set_task_state(job_id, 1, State.DONE)
    store.set_task_state(job_id, 2, State.FAILED, "boom")
    store.set_job_state(job_id, State.FAILED, "boom")

    store.reset_for_continue(job_id)
    job = store.get_job(job_id)
    assert job is not None
    assert (job.state, job.reason) == (State.PENDING, None)
    assert [(t.state, t.reason) for t in store.tasks(job_id)] == [
        (State.PENDING, None),
        (State.DONE, None),
        (State.FAILED, CONTINUE_REASON),
        (State.PENDING, None),
    ]


PATCH_TASKS = [(TaskKind.AUDIO, "audio"), (TaskKind.VIDEO, "v1"), (TaskKind.VIDEO, "v2"), (TaskKind.MUX, "mux")]
RANGES = (FrameRange(10, 20), FrameRange(50, 50))


def _patched_job(store: Store) -> int:
    """A done job, then a patch of both its video tasks."""
    store.ensure_queue("main", on_failure=OnFailure.STOP)
    job_id = store.add_job("main", SPEC, PATCH_TASKS)
    for index in range(len(PATCH_TASKS)):
        store.set_task_state(job_id, index, State.DONE)
    store.set_job_state(job_id, State.DONE)
    store.reset_for_patch(job_id, [1, 2], RANGES)
    return job_id


def test_patch_runs_the_video_tasks_and_the_mux_again(store: Store) -> None:
    job_id = _patched_job(store)
    job = store.get_job(job_id)
    assert job is not None
    assert job.state == State.PENDING
    assert [(t.state, t.reason, t.patch) for t in store.tasks(job_id)] == [
        (State.DONE, None, ()),
        (State.PENDING, "Patches frames 10-20, 50", RANGES),
        (State.PENDING, "Patches frames 10-20, 50", RANGES),
        (State.PENDING, None, ()),
    ]

    store.clear_patch(job_id, 1)
    assert [t.patch for t in store.tasks(job_id)] == [(), (), RANGES, ()]


def test_retry_and_continue_run_a_stopped_patch_again(store: Store) -> None:
    job_id = _patched_job(store)
    store.set_task_state(job_id, 1, State.FAILED, "boom")
    store.set_job_state(job_id, State.FAILED, "boom")
    store.reset_for_retry(job_id)
    assert (store.tasks(job_id)[1].state, store.tasks(job_id)[1].reason) == (State.PENDING, "Patches frames 10-20, 50")

    store.set_task_state(job_id, 1, State.CANCELLED, "Stopped by the user")
    store.set_job_state(job_id, State.CANCELLED)
    store.reset_for_continue(job_id)
    task = store.tasks(job_id)[1]
    assert (task.state, task.reason, task.patch) == (State.PENDING, "Patches frames 10-20, 50", RANGES), (
        "a patch never continues from a partial output"
    )


def test_a_version_1_database_is_upgraded(tmp_path: Path) -> None:
    path = tmp_path / "kazesynth.db"
    with Store(path, ADAPTERS) as old:
        old.ensure_queue("main", on_failure=OnFailure.STOP)
        job_id = old.add_job("main", SPEC, TASKS)
    with contextlib.closing(sqlite3.connect(path)) as db:
        db.executescript(
            "ALTER TABLE tasks DROP COLUMN patch; ALTER TABLE queues DROP COLUMN on_done; PRAGMA user_version = 1;"
        )

    with Store(path, ADAPTERS) as store:
        assert [t.label for t in store.tasks(job_id)] == ["node 0", "mux"]
        store.reset_for_patch(job_id, [0], RANGES)
        assert store.tasks(job_id)[0].patch == RANGES
    with contextlib.closing(sqlite3.connect(path)) as db:
        assert db.execute("PRAGMA user_version").fetchone() == (SCHEMA_VERSION,)


def test_a_version_2_database_is_upgraded(tmp_path: Path) -> None:
    path = tmp_path / "kazesynth.db"
    with Store(path, ADAPTERS) as old:
        old.ensure_queue("main", on_failure=OnFailure.STOP)
    with contextlib.closing(sqlite3.connect(path)) as db:
        db.executescript("ALTER TABLE queues DROP COLUMN on_done; PRAGMA user_version = 2;")

    with Store(path, ADAPTERS) as store:
        assert store.get_queue("main") == QueueRecord("main", 1, OnFailure.STOP, OnDone.RUNNING, paused=False)
    with contextlib.closing(sqlite3.connect(path)) as db:
        assert db.execute("PRAGMA user_version").fetchone() == (SCHEMA_VERSION,)


def test_recover_interrupted(store: Store) -> None:
    store.ensure_queue("main", on_failure=OnFailure.STOP)
    job_id = store.add_job("main", SPEC, TASKS)
    store.set_job_state(job_id, State.RUNNING)
    store.set_task_state(job_id, 0, State.DONE)
    store.set_task_state(job_id, 1, State.RUNNING)

    assert store.recover_interrupted() == 1
    job = store.get_job(job_id)
    assert job is not None
    assert job.state == State.PENDING
    assert job.reason is not None
    assert "Resumed" in job.reason
    assert [t.state for t in store.tasks(job_id)] == [State.DONE, State.PENDING], "done tasks stay done"


def test_interpreters(store: Store, tmp_path: Path) -> None:
    assert store.interpreter_for(tmp_path) is None
    store.remember_interpreter(tmp_path, Path("a/python.exe"))
    store.remember_interpreter(tmp_path, Path("b/python.exe"))
    assert store.interpreter_for(tmp_path) == Path("b/python.exe")


def test_data_survives_reopen(tmp_path: Path) -> None:
    path = tmp_path / "kazesynth.db"
    store = Store(path, ADAPTERS)
    store.ensure_queue("main", on_failure=OnFailure.STOP)
    job_id = store.add_job("main", SPEC, TASKS)
    store.close()

    reopened = Store(path, ADAPTERS)
    job = reopened.get_job(job_id)
    assert job is not None
    assert job.spec == SPEC


def test_move_and_delete_jobs(store: Store) -> None:
    store.ensure_queue("main", on_failure=OnFailure.STOP)
    store.ensure_queue("other", on_failure=OnFailure.STOP)
    a = store.add_job("main", SPEC, TASKS)
    other = store.add_job("other", SPEC, TASKS)
    b = store.add_job("main", SPEC, TASKS)

    assert [j.id for j in store.list_jobs("main")] == [a, b]
    assert store.move_job(b, -1), "the job in another queue in between is skipped"
    assert [j.id for j in store.list_jobs("main")] == [b, a]
    assert not store.move_job(b, -1), "already first"
    assert not store.move_job(a, 1), "already last"
    assert [j.id for j in store.list_jobs("other")] == [other]

    store.delete_job(a)
    assert store.get_job(a) is None
    assert store.tasks(a) == []


def test_update_job_resets_state_and_tasks(store: Store) -> None:
    store.ensure_queue("main", on_failure=OnFailure.STOP)
    store.ensure_queue("other", on_failure=OnFailure.STOP)
    job_id = store.add_job("main", SPEC, TASKS)
    store.set_task_state(job_id, 0, State.DONE)
    store.set_job_state(job_id, State.FAILED, "boom")

    changed = JobSpec(name="renamed", script=SPEC.script, tracks=SPEC.tracks)
    store.update_job(job_id, "other", changed, [(TaskKind.VIDEO, "only task")])
    job = store.get_job(job_id)
    assert job is not None
    assert (job.spec, job.queue, job.state, job.reason) == (changed, "other", State.PENDING, None)
    assert [(t.label, t.state) for t in store.tasks(job_id)] == [("only task", State.PENDING)]
