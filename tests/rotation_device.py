"""A fake device that keeps the two settings of the rotation.

`RotationAndroid` is a `FakeAndroid` that also answers the one read and the
writes of the rotation. The commands are typed out here, no part of them is
taken from stateset, so a change of a character there is refused. A test can
make a write or a read go wrong.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

from tests.adbwire.fake_adb_server import Reset
from tests.fake_device import FakeAndroid

if TYPE_CHECKING:
    from collections.abc import Callable, Collection

AUTO_KEY = "accelerometer_rotation"
FIXED_KEY = "user_rotation"
READ = (
    "wm size; echo uiprobe-exit:$?;"
    " settings get system accelerometer_rotation; echo uiprobe-exit:$?;"
    " settings get system user_rotation; echo uiprobe-exit:$?;"
    " wm size; echo uiprobe-exit:$?"
)
_ONE = (
    r"(?:settings put system accelerometer_rotation [01]"
    r"|settings put system user_rotation [0-3]"
    r"|settings delete system (?:accelerometer_rotation|user_rotation))"
)
WRITE = re.compile(rf"\A{_ONE}(?: && {_ONE})?; echo uiprobe-exit:\$\?\Z")
_MARKER = "; echo uiprobe-exit:$?"


class RotationAndroid(FakeAndroid):
    """A device with the settings of the rotation; None: a setting is not set.

    Attributes:
        auto: ``accelerometer_rotation``.
        fixed: ``user_rotation``.
        override_size: The size that was set, printed after the physical one.
        deleted_reads_zero: A deleted setting reads ``0``, not ``null``.
        crlf: The lines of every reply end with CR LF.
        write_ignored: A write changes nothing and reports success.
        first_part_only: Only the first part of a write runs; the exit status
            is 1.
        write_reply: Answered to a write in place of its own reply.
        read_replies: The number of a read (1-based) to what it answers.
        drop_write: The connection is reset after a write took effect.
        after_request: Run after each read (``"read"``) and write
            (``"write"``) of the rotation, before its reply is sent.
    """

    def __init__(
        self,
        *args: Any,  # noqa: ANN401 - passed on to FakeAndroid
        auto: int | None = 1,
        fixed: int | None = 0,
        override_size: tuple[int, int] | None = None,
        **kwargs: Any,  # noqa: ANN401
    ) -> None:
        self.auto = auto
        self.fixed = fixed
        self.override_size = override_size
        self.deleted: set[str] = set()
        self.deleted_reads_zero = False
        self.crlf = False
        self.write_ignored = False
        self.first_part_only = False
        self.write_reply: bytes | None = None
        self.read_replies: dict[int, bytes | Reset] = {}
        self.reads = 0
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
            return self._read_rotation()
        if WRITE.fullmatch(command):
            return self._write_rotation(command)
        return super()._shell(command)

    def _lines_of(self, text: str) -> bytes:
        return text.replace("\n", "\r\n" if self.crlf else "\n").encode()

    def _value(self, key: str, value: int | None) -> str:
        if value is not None:
            return str(value)
        return "0" if self.deleted_reads_zero and key in self.deleted else "null"

    def _read_rotation(self) -> bytes | Reset:
        with self._lock:
            self.reads += 1
            size = "Physical size: {}x{}\n".format(*self.display)
            if self.override_size is not None:
                size += "Override size: {}x{}\n".format(*self.override_size)
            text = "".join(
                f"{part}uiprobe-exit:0\n"
                for part in (
                    size,
                    f"{self._value(AUTO_KEY, self.auto)}\n",
                    f"{self._value(FIXED_KEY, self.fixed)}\n",
                    size,
                )
            )
            reply = self.read_replies.get(self.reads, self._lines_of(text))
        if self.after_request is not None:
            self.after_request("read")
        return reply

    def _write_rotation(self, command: str) -> bytes | Reset:
        parts = command.removesuffix(_MARKER).split(" && ")
        with self._lock:
            out, status = "", 0
            if self.write_ignored:
                parts = []
            elif self.first_part_only:
                parts, status = parts[:1], 1
            for part in parts:
                _, action, _, key, *value = part.split()
                name = "auto" if key == AUTO_KEY else "fixed"
                if action == "put":
                    setattr(self, name, int(value[0]))
                    self.deleted.discard(key)
                else:
                    there = getattr(self, name) is not None
                    setattr(self, name, None)
                    if there:
                        self.deleted.add(key)
                    out += f"Deleted {int(there)} rows\n"
            reply = self._lines_of(f"{out}uiprobe-exit:{status}\n")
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
