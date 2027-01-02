"""A fake device that keeps a font size.

`FontSizeAndroid` is a `FakeAndroid` that also answers the read and the changes of
the font size. The commands are typed out here, no part of them is taken from
stateset. As Android does, it can write the setting once more by itself. A test
can make a change or a read go wrong.
"""

from __future__ import annotations

import re
import struct
from fractions import Fraction
from typing import TYPE_CHECKING, Any

from tests.adbwire.fake_adb_server import Reset
from tests.fake_device import FakeAndroid

if TYPE_CHECKING:
    from collections.abc import Callable, Collection

READ = "settings get system font_scale; echo uiprobe-exit:$?"
WRITE = re.compile(
    r"\Asettings (?:put system font_scale ([0-9]+(?:\.[0-9]+)?)"
    r"|delete system font_scale); echo uiprobe-exit:\$\?\Z"
)


def nearest_float32(text: str) -> float:
    """The 32-bit float nearest to a decimal number, without a step between."""
    (bits,) = struct.unpack("I", struct.pack("f", float(text)))
    near = [
        (abs(Fraction(value) - Fraction(text)), number % 2, value)
        for number in (bits - 1, bits, bits + 1)
        for value in struct.unpack("f", struct.pack("I", number))
    ]
    return min(near)[2]


def as_android_writes(text: str) -> str:
    """The factor as Java prints a 32-bit float: the shortest text for it."""
    kept = nearest_float32(text)
    wanted = struct.pack("f", kept)
    for digits in range(1, 10):
        short = f"{kept:.{digits}g}"
        if struct.pack("f", float(short)) == wanted:
            return str(float(short))
    raise AssertionError(text)


class FontSizeAndroid(FakeAndroid):
    """A device with the setting of the font size.

    Attributes:
        font: The text of the setting; None: it is not set.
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
        font: str | None = "1.0",
        **kwargs: Any,  # noqa: ANN401
    ) -> None:
        self.font = font
        self.write_ignored = False
        self.write_reply: bytes | None = None
        self.read_replies: dict[int, bytes | Reset] = {}
        self.font_reads = 0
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

    def settle(self) -> None:
        """Write the setting once more, as Android does after a change."""
        with self._lock:
            self.font = as_android_writes(self.font or "1.0")

    def _shell(self, command: str) -> bytes | Reset:
        if command == READ:
            return self._read_font()
        match = WRITE.fullmatch(command)
        if match:
            return self._write_font(command, match[1])
        return super()._shell(command)

    def _read_font(self) -> bytes | Reset:
        with self._lock:
            self.font_reads += 1
            text = "null" if self.font is None else self.font
            own = f"{text}\nuiprobe-exit:0\n".encode()
            reply = self.read_replies.get(self.font_reads, own)
        if self.after_request is not None:
            self.after_request("read")
        return reply

    def _write_font(self, command: str, text: str | None) -> bytes | Reset:
        with self._lock:
            there = int(self.font is not None)
            out = f"Deleted {there} rows\n" if text is None else ""
            if not self.write_ignored:
                self.font = text
            reply = f"{out}uiprobe-exit:0\n".encode()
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
