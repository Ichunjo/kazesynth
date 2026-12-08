"""
The process that runs jobs, and the control server that lets clients talk to it.

Only the process that holds the instance lock runs jobs: ``kaze daemon`` or ``kaze run``.
Clients send it the requests that touch running jobs.
They read job lists from the store.
"""

import asyncio
import contextlib
import hmac
import os
import secrets
import subprocess
import sys
import time
import traceback
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Final

from . import power
from .adapters import ADAPTERS, Adapter
from .config import Settings
from .control import (
    CONTROL_VERSION,
    HOST,
    LINE_LIMIT,
    ControlEvent,
    ControlInfo,
    Message,
    ShutdownChanged,
    decode,
    encode,
    event_to_dict,
    remove_info,
    write_info,
)
from .exception import AlreadyRunningError, ConfigError
from .jobfile import spec_from_json
from .lock import InstanceLock
from .model import FrameRange, JobSpec, OnFailure, Shutdown, State
from .paths import Paths
from .runner import MuxProgress, Progress
from .scheduler import JobChanged, JobPaused, Scheduler, SchedulerEvent, TaskChanged, TaskOutput
from .store import Store

WRITE_BUFFER_LIMIT: Final = 4 << 20
"""A client that stops reading is dropped when this much data waits for it. It can reconnect."""

LOCK_WAIT: Final = 5.0
"""How long ``kaze daemon`` waits for the lock. A previous daemon may be exiting."""


class JobServer:
    """Runs the scheduler and serves control clients."""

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
        shutdown_when_done: bool = False,
    ) -> None:
        self.scheduler = Scheduler(
            store,
            settings,
            paths,
            worker,
            adapters=adapters,
            on_event=self._on_event,
            poll_interval=poll_interval,
        )
        self.last_seen = time.monotonic()
        self._settings = settings
        self._settings_key = _file_key(paths.settings_file)  # the version of settings.toml in use
        self._poll_interval = poll_interval
        self._paths = paths
        self._adapters = adapters
        self._forward = on_event or (lambda _: None)
        self._token = secrets.token_urlsafe(32)
        self._server: asyncio.Server | None = None
        self._run: asyncio.Task[None] | None = None
        self._clients: set[asyncio.StreamWriter] = set()
        self._replay: dict[int, dict[str, SchedulerEvent]] = {}
        # For each running job, the last events that describe it. A new client gets them first.
        self._awake = False  # True while this process keeps the computer awake
        self._shutdown = Shutdown.ARMED if shutdown_when_done else Shutdown.OFF
        self._shutdown_has_work = False  # True once a job has run while the shutdown is armed

    @property
    def client_count(self) -> int:
        return len(self._clients)

    async def start(self, *, background: bool) -> ControlInfo:
        """Listen on a free loopback port. Returns what the connection file must hold."""
        self._server = await asyncio.start_server(self._serve_client, HOST, 0, limit=LINE_LIMIT)
        port = int(self._server.sockets[0].getsockname()[1])
        return ControlInfo(pid=os.getpid(), port=port, token=self._token, background=background)

    async def run(self, grace: float | None) -> None:
        """
        Run the scheduler until nothing can run, or until a client asks to stop.

        Meanwhile, reload ``settings.toml`` when it changes.

        With ``grace``, an idle process also waits for its clients to leave, then ``grace`` more seconds.
        When the shutdown is armed and a job has run, an idle process returns at once and shuts the computer down.
        """

        def keep_alive() -> bool:
            if grace is None or self._shutdown_due():
                return False
            return self.client_count > 0 or time.monotonic() - self.last_seen < grace

        run = self._run = asyncio.create_task(self.scheduler.run(until_idle=True, keep_alive=keep_alive))
        watch = asyncio.create_task(self._watch_settings())
        try:
            # A stop request cancels the task. ``wait`` does not raise for that, so the stop ends here quietly.
            await asyncio.wait({run})
        finally:
            # If this coroutine was cancelled (Ctrl+C), cancel the running jobs too, and wait for them.
            watch.cancel()
            run.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await run
            self._set_awake(False)
            with contextlib.suppress(asyncio.CancelledError):
                await watch

        # A stop request cancelled the task: the user is there, so the computer stays on.
        if not run.cancelled() and self._shutdown_due():
            self._start_shutdown()

    async def close(self) -> None:
        """Stop listening and disconnect every client."""
        if self._server is not None:
            self._server.close()
        for writer in list(self._clients):
            writer.close()
        if self._server is not None:
            await self._server.wait_closed()

    # Events
    def _on_event(self, event: SchedulerEvent) -> None:
        self._forward(event)
        self._remember(event)
        if isinstance(event, JobChanged):
            self._set_awake(self._settings.keep_awake and self.scheduler.active_count > 0)
            if event.state == State.RUNNING and self._shutdown is Shutdown.ARMED:
                self._shutdown_has_work = True
        self._broadcast(event)

    def _broadcast(self, event: ControlEvent) -> None:
        if not self._clients:
            return

        line = encode({"event": event_to_dict(event)})
        for writer in list(self._clients):
            if writer.transport.get_write_buffer_size() > WRITE_BUFFER_LIMIT:
                self._clients.discard(writer)
                writer.close()
            else:
                writer.write(line)

    def _remember(self, event: SchedulerEvent) -> None:
        match event:
            case JobChanged(job_id=job_id, state=State.RUNNING):
                self._replay[job_id] = {"job": event}
            case JobChanged(job_id=job_id):
                self._replay.pop(job_id, None)
            case TaskChanged(job_id=job_id, state=State.RUNNING) if job_id in self._replay:
                self._replay[job_id].pop("progress", None)
                self._replay[job_id]["task"] = event
            case TaskOutput(job_id=job_id, event=Progress() | MuxProgress()) if job_id in self._replay:
                self._replay[job_id]["progress"] = event
            case JobPaused(job_id=job_id, paused=True) if job_id in self._replay:
                self._replay[job_id]["paused"] = event
            case JobPaused(job_id=job_id, paused=False) if job_id in self._replay:
                self._replay[job_id].pop("paused", None)
            case _:
                pass

    # Clients
    async def _serve_client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            async with asyncio.timeout(10):
                hello = decode(await reader.readline())
            if not self._accept(hello, writer):
                return

            # No await between the replay and this line, so the client misses no event.
            self._clients.add(writer)
            await writer.drain()
            while line := await reader.readline():
                reply = await self._answer(decode(line))
                if writer in self._clients:
                    writer.write(encode(reply))
        except OSError, ValueError:
            pass  # the client went away, or sent something that is not a message
        finally:
            if writer in self._clients:
                self._clients.discard(writer)
                self.last_seen = time.monotonic()
            writer.close()

    def _accept(self, hello: Message, writer: asyncio.StreamWriter) -> bool:
        """Check the hello. Write the hello reply and the state of the running jobs."""
        token = str(hello.get("token", "")).encode("utf-8")
        if hello.get("op") != "hello" or not hmac.compare_digest(token, self._token.encode("utf-8")):
            writer.write(encode({"error": "Wrong token. Restart the TUI or the command."}))
            return False

        if hello.get("version") != CONTROL_VERSION:
            writer.write(encode({"error": f"Control version {hello.get('version')} is not {CONTROL_VERSION}."}))
            return False

        writer.write(encode({"hello": {"version": CONTROL_VERSION, "pid": os.getpid()}}))
        for events in self._replay.values():
            for event in events.values():
                writer.write(encode({"event": event_to_dict(event)}))
        if self._shutdown is Shutdown.ARMED:
            writer.write(encode({"event": event_to_dict(ShutdownChanged(self._shutdown))}))

        return True

    async def _answer(self, request: Message) -> Message:
        reply_id = request.get("id")
        try:
            value = await self._call(str(request.get("op")), request)
        except (ValueError, ConfigError) as error:
            return {"reply": reply_id, "error": str(error)}
        except Exception:  # ruff: ignore[blind-except] - a bug in one request must not stop the jobs
            details = traceback.format_exc()
            print(f"Unexpected error in request {request.get('op')!r}:\n{details}", file=sys.stderr)
            return {"reply": reply_id, "error": f"Unexpected error:\n{details}"}

        return {"reply": reply_id, "value": value}

    async def _call(self, op: str, request: Message) -> int | None:
        scheduler = self.scheduler
        match op:
            case "ping":
                pass  # the reply comes after the replay of the running jobs (see control.py)
            case "add_job":
                return scheduler.add_job(self._spec(request), str(request["queue"]))
            case "replace_job":
                scheduler.replace_job(int(request["job_id"]), self._spec(request), str(request["queue"]))
            case "remove_job":
                scheduler.remove_job(int(request["job_id"]))
            case "retry_job":
                scheduler.retry_job(int(request["job_id"]))
            case "continue_job":
                scheduler.continue_job(int(request["job_id"]))
            case "patch_job":
                ranges = [FrameRange(int(start), int(end)) for start, end in request["ranges"]]
                scheduler.patch_job(int(request["job_id"]), ranges)
            case "cancel_job":
                await scheduler.cancel_job(int(request["job_id"]))
            case "pause_job":
                await scheduler.pause_job(int(request["job_id"]))
            case "resume_job":
                await scheduler.resume_job(int(request["job_id"]))
            case "set_queue_paused":
                scheduler.set_queue_paused(str(request["name"]), paused=bool(request["paused"]))
            case "update_queue":
                concurrency, on_failure = request.get("concurrency"), request.get("on_failure")
                scheduler.update_queue(
                    str(request["name"]),
                    concurrency=None if concurrency is None else int(concurrency),
                    on_failure=None if on_failure is None else OnFailure(on_failure),
                )
            case "set_shutdown_when_done":
                self._arm_shutdown(enabled=bool(request["enabled"]))
            case "reload_settings":
                self._reload_settings()
            case "stop":
                if self._run is not None:
                    self._run.cancel()
            case _:
                raise ValueError(f"Unknown request {op!r}")
        return None

    def _spec(self, request: Message) -> JobSpec:
        return spec_from_json(str(request["spec"]), self._adapters)

    # Settings
    async def _watch_settings(self) -> None:
        while True:
            await asyncio.sleep(self._poll_interval)
            self._check_settings()

    def _check_settings(self) -> None:
        """Reload ``settings.toml`` if it changed since the last load, for example after an edit by hand."""
        if _file_key(self._paths.settings_file) == self._settings_key:
            return
        try:
            self._reload_settings()
        except (ConfigError, OSError, ValueError) as error:
            print(f"settings.toml changed, but the old settings stay: {error}", file=sys.stderr)
            return
        print("settings.toml changed: reloaded", file=sys.stderr)

    def _reload_settings(self) -> None:
        """Read ``settings.toml`` again. On ConfigError, the old settings stay."""
        # Before the read: a save that happens during the read changes the key again, so it is not missed.
        self._settings_key = _file_key(self._paths.settings_file)
        self._settings = Settings.load(self._paths.settings_file)
        self.scheduler.update_settings(self._settings)
        self._set_awake(self._settings.keep_awake and self.scheduler.active_count > 0)

    # Power
    def _arm_shutdown(self, *, enabled: bool) -> None:
        if enabled and not power.can_shut_down():
            raise ValueError(power.SHUTDOWN_UNSUPPORTED)
        self._shutdown_has_work = self.scheduler.active_count > 0
        self._set_shutdown(Shutdown.ARMED if enabled else Shutdown.OFF)

    def _set_shutdown(self, state: Shutdown) -> None:
        self._shutdown = state
        self._broadcast(ShutdownChanged(state))

    def _shutdown_due(self) -> bool:
        return self._shutdown is Shutdown.ARMED and self._shutdown_has_work

    def _start_shutdown(self) -> None:
        """Start the system countdown, and tell the clients. The process exits after this."""
        try:
            power.shut_down()
        except (OSError, subprocess.CalledProcessError) as error:
            print(f"All jobs are done, but the computer cannot shut down: {error}", file=sys.stderr)
            self._set_shutdown(Shutdown.OFF)
            return

        print(
            f"All jobs are done. The computer shuts down in {power.SHUTDOWN_DELAY} seconds. "
            f"`{power.cancel_command()}` cancels it.",
            file=sys.stderr,
        )
        self._set_shutdown(Shutdown.STARTED)

    def _set_awake(self, awake: bool) -> None:
        """Keep the computer awake, or let it sleep. Only a change calls the system."""
        if awake == self._awake:
            return
        self._awake = awake
        if awake:
            power.hold_awake()
        else:
            power.release_awake()


async def serve_jobs(
    paths: Paths,
    settings: Settings,
    worker: Path,
    *,
    background: bool,
    grace: float | None = None,
    jobs: Sequence[tuple[JobSpec, str]] = (),
    adapters: Mapping[str, Adapter] = ADAPTERS,
    on_event: Callable[[SchedulerEvent], None] | None = None,
    poll_interval: float = 5.0,
    lock_wait: float = 0.0,
    shutdown_when_done: bool = False,
) -> None:
    """
    Add ``jobs``, then run jobs until nothing can run, and serve control clients meanwhile.

    With ``grace`` (``kaze daemon``), an idle process also waits for its clients to leave, then ``grace`` more seconds.
    With ``shutdown_when_done``, the computer shuts down once a job has run and nothing more can start.
    Raises AlreadyRunningError when another process holds the lock.
    """
    lock = InstanceLock(paths.lock_file)
    try:
        async with asyncio.timeout(lock_wait):
            await lock.acquire()
    except TimeoutError:
        raise AlreadyRunningError(
            "Kazé is already running jobs in another process. "
            "Add jobs with `kaze add` or the TUI; `kaze stop` stops that process."
        ) from None

    try:
        with Store(paths.database, adapters) as store:
            server = JobServer(
                store,
                settings,
                paths,
                worker,
                adapters=adapters,
                on_event=on_event,
                poll_interval=poll_interval,
                shutdown_when_done=shutdown_when_done,
            )

            info = await server.start(background=background)

            try:
                write_info(paths.daemon_file, info)
                for spec, queue in jobs:
                    server.scheduler.add_job(spec, queue)
                await server.run(grace)
            finally:
                remove_info(paths.daemon_file, info.pid)
                await server.close()
    finally:
        lock.release()


def _file_key(path: Path) -> tuple[int, int] | None:
    try:
        stat = path.stat()
    except OSError:  # missing
        return None
    return stat.st_mtime_ns, stat.st_size
