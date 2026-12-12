"""One control client: the hello handshake, the replay of the current state, then requests."""

import asyncio
import hmac
import os
from collections.abc import Awaitable, Callable, Iterable
from typing import Final

from ..core.model import Shutdown
from .control import CONTROL_VERSION, ControlEvent, Message, ShutdownChanged, decode, encode, event_to_dict

HELLO_TIMEOUT: Final = 10.0


class ClientConnection:
    def __init__(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        *,
        token: str,
        replay: Callable[[], Iterable[ControlEvent]],
        shutdown: Callable[[], Shutdown],
        answer: Callable[[Message], Awaitable[Message]],
        register: Callable[[asyncio.StreamWriter], None],
        unregister: Callable[[asyncio.StreamWriter], None],
    ) -> None:
        self._reader = reader
        self._writer = writer
        self._token = token
        self._replay = replay
        self._shutdown = shutdown
        self._answer = answer
        self._register = register
        self._unregister = unregister
        self._active = False

    async def serve(self) -> None:
        try:
            async with asyncio.timeout(HELLO_TIMEOUT):
                hello = decode(await self._reader.readline())
            if not self._accept(hello):
                return

            # No await between the replay and this line, so the client misses no event.
            self._active = True
            self._register(self._writer)
            await self._writer.drain()
            while line := await self._reader.readline():
                reply = await self._answer(decode(line))
                if self._active:
                    self._writer.write(encode(reply))
        except OSError, ValueError:
            pass  # the client went away, or sent something that is not a message
        finally:
            if self._active:
                self._active = False
                self._unregister(self._writer)
            self._writer.close()

    def _accept(self, hello: Message) -> bool:
        token = str(hello.get("token", "")).encode("utf-8")
        if hello.get("op") != "hello" or not hmac.compare_digest(token, self._token.encode("utf-8")):
            self._writer.write(encode({"error": "Wrong token. Restart the TUI or the command."}))
            return False

        if hello.get("version") != CONTROL_VERSION:
            self._writer.write(encode({"error": f"Control version {hello.get('version')} is not {CONTROL_VERSION}."}))
            return False

        self._writer.write(encode({"hello": {"version": CONTROL_VERSION, "pid": os.getpid()}}))
        for event in self._replay():
            self._writer.write(encode({"event": event_to_dict(event)}))
        if self._shutdown() is Shutdown.ARMED:
            self._writer.write(encode({"event": event_to_dict(ShutdownChanged(self._shutdown()))}))

        return True
