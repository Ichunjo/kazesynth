"""
Starts jobs as the queues allow and forwards their events.
Only the process that holds the instance lock runs this (``kaze daemon`` or ``kaze run``).
"""

import asyncio
import contextlib
import shutil
import traceback
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

from ..adapters import ADAPTERS, Adapter
from ..config.settings import Settings
from ..core.events import JobChanged, JobPaused, QueueChanged, SchedulerEvent
from ..core.model import FrameRange, JobSpec, OnDone, OnFailure, QueueRecord, State, TaskKind
from ..core.paths import Paths
from ..store import Store
from . import patching
from .jobrunner import ActiveJob, JobRunner
from .planning import CLOSED_REASON, STOPPED, plan_tasks
from .runner import EncodeRun


class Scheduler:
    def __init__(
        self,
        store: Store,
        settings: Settings,
        paths: Paths,
        worker: Path,
        *,
        adapters: Mapping[str, Adapter] = ADAPTERS,
        on_event: Callable[[SchedulerEvent], None] | None = None,
        poll_interval: float = 5.0,
    ) -> None:
        self._store = store
        self._settings = settings
        self._paths = paths
        self._worker = worker
        self._adapters = adapters
        self._on_event = on_event or (lambda _: None)
        self._active: dict[int, ActiveJob] = {}
        self._poll_interval = poll_interval
        """Also look at the store this often, for jobs added by another process (`kaze add`)."""
        self._wake = asyncio.Event()
        self._runner = JobRunner(store, settings, paths, worker, adapters=adapters, on_event=self._on_event)

    @property
    def active_count(self) -> int:
        return len(self._active)

    # Public API
    def add_job(self, spec: JobSpec, queue: str = "default") -> int:
        self._ensure_queue(queue)
        job_id = self._store.add_job(queue, spec, self._task_rows(spec))
        self._on_event(JobChanged(job_id, State.PENDING))
        self._wake.set()
        return job_id

    def replace_job(self, job_id: int, spec: JobSpec, queue: str) -> None:
        """Replace a job that is not running. It becomes pending and all its tasks run again."""
        if job_id in self._active:
            raise ValueError(f"Job {job_id} is running; cancel it before editing")
        if self._store.get_job(job_id) is None:
            raise ValueError(f"Job {job_id} does not exist")
        self._ensure_queue(queue)
        self._store.update_job(job_id, queue, spec, self._task_rows(spec))
        self._on_event(JobChanged(job_id, State.PENDING))
        self._wake.set()

    def remove_job(self, job_id: int) -> None:
        """Remove a job that is not running, with its logs. Encoded files are kept."""
        if job_id in self._active:
            raise ValueError(f"Job {job_id} is running; cancel it before removing it")
        self._store.delete_job(job_id)
        shutil.rmtree(self._paths.job_logs(job_id), ignore_errors=True)

    def retry_job(self, job_id: int) -> None:
        job = self._store.get_job(job_id)
        if job is None or job.state not in {State.FAILED, State.CANCELLED}:
            raise ValueError(f"Job {job_id} is not failed or cancelled")
        self._store.reset_for_retry(job_id)
        self._on_event(JobChanged(job_id, State.PENDING))
        self._wake.set()

    def continue_job(self, job_id: int) -> None:
        """Like ``retry_job``, but a stopped video encode continues from its partial output."""
        job = self._store.get_job(job_id)
        if job is None or job.state not in {State.FAILED, State.CANCELLED}:
            raise ValueError(f"Job {job_id} is not failed or cancelled")

        for record, task in zip(self._store.tasks(job_id), plan_tasks(job.spec, self._adapters), strict=True):
            if task.kind is not TaskKind.VIDEO or task.track is None or record.state not in STOPPED:
                continue

            track = job.spec.tracks[task.track]
            adapter = self._adapters[track.encoder.tool]
            problem = adapter.continue_problem(track.encoder.options, track.encoder.extra_args)
            if problem is not None:
                raise ValueError(f"Job {job_id} cannot continue: {problem}. Retry it instead")

        self._store.reset_for_continue(job_id)
        self._on_event(JobChanged(job_id, State.PENDING))
        self._wake.set()

    def patch_job(self, job_id: int, ranges: Sequence[FrameRange]) -> None:
        """Encode ``ranges`` of the videos of a finished job again, then mux it again. Done audio is kept."""
        patching.check_ranges(ranges)
        job = self._store.get_job(job_id)

        if job is None or job_id in self._active or job.state not in {State.DONE, *STOPPED}:
            raise ValueError(f"Job {job_id} is not done, failed or cancelled")

        video: list[int] = []
        for record, task in zip(self._store.tasks(job_id), plan_tasks(job.spec, self._adapters), strict=True):
            if task.kind is not TaskKind.VIDEO or task.track is None:
                continue

            track = job.spec.tracks[task.track]
            adapter = self._adapters[track.encoder.tool]
            if (problem := adapter.continue_problem(track.encoder.options, track.encoder.extra_args)) is not None:
                raise ValueError(f"Job {job_id} cannot be patched: {problem}")
            if record.state != State.DONE and not record.patch:
                raise ValueError(f"Job {job_id} cannot be patched: its video is not encoded yet. Retry or continue it")
            if not track.output.exists():
                raise ValueError(
                    f"Job {job_id} cannot be patched: {track.output} does not exist. "
                    "The mux deletes it when keep_intermediates is false"
                )
            video.append(record.index)

        if not video:
            raise ValueError(f"Job {job_id} has no video to patch")
        self._store.reset_for_patch(job_id, video, ranges)
        self._on_event(JobChanged(job_id, State.PENDING))
        self._wake.set()

    async def cancel_job(self, job_id: int) -> None:
        active = self._active.get(job_id)
        if active is not None:
            active.cancelled = True
            if active.run is not None:
                await active.run.stop()
            elif active.task is not None:
                # Validating or probing: cancelling the task kills that worker.
                active.task.cancel()
            return
        job = self._store.get_job(job_id)
        if job is not None and job.state == State.PENDING:
            self._store.set_job_state(job_id, State.CANCELLED)
            self._on_event(JobChanged(job_id, State.CANCELLED))

    async def pause_job(self, job_id: int) -> None:
        """Pause the running encode of a job. A mux cannot pause; it is short."""
        active = self._active.get(job_id)
        if active is not None:
            active.paused = True
            if isinstance(active.run, EncodeRun):
                await active.run.pause()
            self._on_event(JobPaused(job_id, paused=True))

    async def resume_job(self, job_id: int) -> None:
        active = self._active.get(job_id)
        if active is not None:
            active.paused = False
            if isinstance(active.run, EncodeRun):
                await active.run.resume()
            self._on_event(JobPaused(job_id, paused=False))

    def is_active(self, job_id: int) -> bool:
        return job_id in self._active

    def is_paused(self, job_id: int) -> bool:
        active = self._active.get(job_id)
        return active is not None and active.paused

    def set_queue_paused(self, name: str, *, paused: bool) -> None:
        self._store.update_queue(name, paused=paused)
        self._emit_queue(name)
        self._wake.set()

    def update_queue(
        self,
        name: str,
        *,
        concurrency: int | None = None,
        on_failure: OnFailure | None = None,
        on_done: OnDone | None = None,
    ) -> None:
        self._store.update_queue(name, concurrency=concurrency, on_failure=on_failure, on_done=on_done)
        self._emit_queue(name)
        self._wake.set()

    def update_settings(self, settings: Settings) -> None:
        """Use new settings. Running jobs keep the binaries they started with."""
        self._settings = settings
        self._runner.update_settings(settings)
        self._wake.set()

    def wake(self) -> None:
        self._wake.set()

    async def run(self, *, until_idle: bool = False, keep_alive: Callable[[], float] | None = None) -> None:
        """
        Start jobs as queues allow.
        Cancelling this coroutine cancels the running jobs.

        With ``until_idle``, return when nothing can run and ``keep_alive()`` is 0 or less.
        ``keep_alive()`` returns how many more seconds an idle scheduler stays.
        It is checked again after that time, at the latest after ``poll_interval``, or on ``wake()``.
        """
        # A new Event per run: an asyncio.Event belongs to the first loop that waits on it.
        self._wake = asyncio.Event()
        self._store.recover_interrupted()
        keep_alive = keep_alive or (lambda: 0.0)
        try:
            while True:
                self._wake.clear()
                self._start_ready_jobs()

                wait = self._poll_interval
                if until_idle and not self._active:
                    stay = keep_alive()
                    if stay <= 0:
                        return
                    wait = min(wait, stay)

                with contextlib.suppress(TimeoutError):
                    async with asyncio.timeout(wait):
                        await self._wake.wait()
        finally:
            running = [active.task for active in self._active.values() if active.task is not None]
            for task in running:
                task.cancel()
            await asyncio.gather(*running, return_exceptions=True)

    # Scheduling
    def _start_ready_jobs(self) -> None:
        limit = self._settings.max_parallel_jobs
        for queue in self._store.list_queues():
            if queue.paused:
                continue
            in_queue = sum(1 for active in self._active.values() if active.job.queue == queue.name)
            for job in self._store.pending_jobs(queue.name):
                if in_queue >= queue.concurrency:
                    break
                if limit and len(self._active) >= limit:
                    return
                if job.id in self._active:
                    continue
                active = ActiveJob(job)
                self._active[job.id] = active
                active.task = asyncio.create_task(self._run_job(active), name=f"job-{job.id}")
                in_queue += 1

    def _ensure_queue(self, name: str) -> None:
        self._store.ensure_queue(name, on_failure=self._settings.on_failure, on_done=self._settings.on_done)

    def _task_rows(self, spec: JobSpec) -> list[tuple[TaskKind, str]]:
        return [(task.kind, task.label) for task in plan_tasks(spec, self._adapters)]

    def _emit_queue(self, name: str) -> None:
        queue = self._store.get_queue(name)
        if queue is not None:
            self._on_event(QueueChanged(queue))

    async def _run_job(self, active: ActiveJob) -> None:
        job = active.job
        self._set_job(job.id, State.RUNNING)
        try:
            state, reason = await self._runner.run(active)
        except asyncio.CancelledError:
            if not active.cancelled:
                self._set_job(job.id, State.CANCELLED, CLOSED_REASON)
                raise
            # cancel_job() cancelled this task during validation or probing.
            state, reason = State.CANCELLED, None
        except Exception:  # ruff: ignore[catch-exception-or-base-exception] - a bug in one job must not stop the other queues
            state, reason = State.FAILED, f"Unexpected error:\n{traceback.format_exc()}"
        finally:
            del self._active[job.id]
            self._wake.set()

        if active.cancelled:
            state, reason = State.CANCELLED, "Cancelled by the user"
        self._set_job(job.id, state, reason)

        queue = self._store.get_queue(job.queue)
        if queue is not None and not queue.paused and self._pauses_after(queue, state):
            self.set_queue_paused(job.queue, paused=True)

    def _pauses_after(self, queue: QueueRecord, state: State) -> bool:
        # Pauses after a failure with ``on_failure = stop`` and after its last job with ``on_done = paused``
        if state == State.FAILED and queue.on_failure is OnFailure.STOP:
            return True
        if queue.on_done is not OnDone.PAUSED:
            return False
        running = any(active.job.queue == queue.name for active in self._active.values())
        return not running and not self._store.pending_jobs(queue.name)

    def _set_job(self, job_id: int, state: State, reason: str | None = None) -> None:
        self._store.set_job_state(job_id, state, reason)
        self._on_event(JobChanged(job_id, state, reason))
