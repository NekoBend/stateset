"""A fake device that keeps a dark mode.

`DarkModeAndroid` is a `FakeAndroid` that also answers the one read and the
change of the dark mode, as Android's source does. The commands are typed out
here, no part of them is taken from stateset. A test can make a change or a read
go wrong.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

from tests.adbwire.fake_adb_server import Reset
from tests.fake_device import FakeAndroid

if TYPE_CHECKING:
    from collections.abc import Callable, Collection

READ = (
    "getprop ro.build.version.sdk; echo uiprobe-exit:$?;"
    " cmd uimode night; echo uiprobe-exit:$?"
)
WRITE = re.compile(
    r"\Acmd uimode night (yes|no|auto|custom|custom_schedule|custom_bedtime);"
    r" echo uiprobe-exit:\$\?\Z"
)


def words_of(level: int) -> tuple[str, ...]:
    """The words that Android takes at this API level."""
    if level >= 33:
        return ("yes", "no", "auto", "custom_schedule", "custom_bedtime")
    return ("yes", "no", "auto", "custom") if level >= 30 else ("yes", "no", "auto")


class DarkModeAndroid(FakeAndroid):
    """A device with a dark mode.

    Attributes:
        level: The API level.
        night: The dark mode in Android's word.
        crlf: The lines of every reply end with CR LF.
        write_ignored: A change does nothing and reports success.
        write_reply: Answered to a change in place of its own reply.
        read_replies: The number of a read (1-based) to what it answers.
        drop_write: The connection is reset after a change took effect.
        after_request: Run after each read (``"read"``) and change
            (``"write"``), before its reply is sent.
    """

    def __init__(
        self,
        *args: Any,  # noqa: ANN401 - passed on to FakeAndroid
        level: int = 36,
        night: str = "no",
        **kwargs: Any,  # noqa: ANN401
    ) -> None:
        self.level = level
        self.night = night
        self.crlf = False
        self.write_ignored = False
        self.write_reply: bytes | None = None
        self.read_replies: dict[int, bytes | Reset] = {}
        self.night_reads = 0
        self.drop_write = False
        self.after_request: Callable[[str], object] | None = None
        super().__init__(*args, **kwargs)

    def allowed(
        self, extra_packages: Collection[str] = ()
    ) -> dict[str, tuple[re.Pattern[str], ...]]:
        rules = super().allowed(extra_packages)
        read = re.compile(rf"\A{re.escape(READ)}\Z")
        rules["shell"] = (*rules["shell"], read, WRITE)
        return rules

    def _shell(self, command: str) -> bytes | Reset:
        if command == READ:
            return self._read_night()
        match = WRITE.fullmatch(command)
        if match:
            return self._write_night(command, match[1])
        return super()._shell(command)

    def _night_reply(self, text: str) -> bytes:
        return text.replace("\n", "\r\n" if self.crlf else "\n").encode()

    def _read_night(self) -> bytes | Reset:
        with self._lock:
            self.night_reads += 1
            text = (
                f"{self.level}\nuiprobe-exit:0\n"
                f"Night mode: {self.night}\nuiprobe-exit:0\n"
            )
            reply = self.read_replies.get(self.night_reads, self._night_reply(text))
        if self.after_request is not None:
            self.after_request("read")
        return reply

    def _write_night(self, command: str, word: str) -> bytes | Reset:
        with self._lock:
            if word not in words_of(self.level):
                reply = (
                    b"Error: mode must be 'yes', 'no', or 'auto'\nuiprobe-exit:255\n"
                )
            else:
                if not self.write_ignored:
                    self.night = word
                reply = self._night_reply(f"Night mode: {self.night}\nuiprobe-exit:0\n")
            if self.write_reply is not None:
                reply = self.write_reply
        if self.after_request is not None:
            self.after_request("write")
        if self.drop_write:
            with self._lock:
                self.dropped.append(command)
                self.dropped_at.append(self._server.admitted)
            return Reset()
        return reply
