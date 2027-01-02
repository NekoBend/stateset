"""A fake device that keeps the three settings of the animations.

`AnimationsAndroid` is a `FakeAndroid` that also answers the one read and the
writes of the animations. The commands are typed out here, no part of them is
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

WINDOW_KEY = "window_animation_scale"
TRANSITION_KEY = "transition_animation_scale"
ANIMATOR_KEY = "animator_duration_scale"
KEYS = (WINDOW_KEY, TRANSITION_KEY, ANIMATOR_KEY)
READ = (
    "settings get global window_animation_scale; echo uiprobe-exit:$?;"
    " settings get global transition_animation_scale; echo uiprobe-exit:$?;"
    " settings get global animator_duration_scale; echo uiprobe-exit:$?"
)
_NUMBER = r"[0-9]+(?:\.[0-9]+)?"
_ONE = rf"settings put global {{key}} {_NUMBER}"
# The three settings, each once and in this order.
WRITE = re.compile(
    rf"\A{' && '.join(_ONE.format(key=key) for key in KEYS)}"
    r"; echo uiprobe-exit:\$\?\Z"
)
_MARKER = "; echo uiprobe-exit:$?"


class AnimationsAndroid(FakeAndroid):
    """A device with the settings of the animations; None: a setting is not set.

    Attributes:
        window: ``window_animation_scale``.
        transition: ``transition_animation_scale``.
        animator: ``animator_duration_scale``.
        write_ignored: A write changes nothing and reports success.
        written_parts: Only this many of the three parts of a write run, the
            first ones; the exit status is then 1. None: all of them.
        write_reply: Answered to a write in place of its own reply.
        read_replies: The number of a read (1-based) to what it answers.
        drop_write: The connection is reset after a write took effect.
        after_request: Run after each read (``"read"``) and write
            (``"write"``) of the animations, before its reply is sent.
    """

    def __init__(
        self,
        *args: Any,  # noqa: ANN401 - passed on to FakeAndroid
        window: str | None = "1.0",
        transition: str | None = "1.0",
        animator: str | None = "1.0",
        **kwargs: Any,  # noqa: ANN401
    ) -> None:
        self.window = window
        self.transition = transition
        self.animator = animator
        self.write_ignored = False
        self.written_parts: int | None = None
        self.write_reply: bytes | None = None
        self.read_replies: dict[int, bytes | Reset] = {}
        self.animation_reads = 0
        self.drop_write = False
        self.after_request: Callable[[str], object] | None = None
        super().__init__(*args, **kwargs)

    @property
    def scales(self) -> tuple[str | None, str | None, str | None]:
        """The three settings, in the order of `KEYS`."""
        return (self.window, self.transition, self.animator)

    def allowed(
        self, extra_packages: Collection[str] = ()
    ) -> dict[str, tuple[re.Pattern[str], ...]]:
        rules = super().allowed(extra_packages)
        read = re.compile(rf"\A{re.escape(READ)}\Z")
        rules["shell"] = (*rules["shell"], read, WRITE)
        return rules

    def _shell(self, command: str) -> bytes | Reset:
        if command == READ:
            return self._read_animations()
        if WRITE.fullmatch(command):
            return self._write_animations(command)
        return super()._shell(command)

    def _read_animations(self) -> bytes | Reset:
        with self._lock:
            self.animation_reads += 1
            own = "".join(
                f"{'null' if text is None else text}\nuiprobe-exit:0\n"
                for text in self.scales
            ).encode()
            reply = self.read_replies.get(self.animation_reads, own)
        if self.after_request is not None:
            self.after_request("read")
        return reply

    def _write_animations(self, command: str) -> bytes | Reset:
        parts = command.removesuffix(_MARKER).split(" && ")
        with self._lock:
            status = 0
            if self.write_ignored:
                parts = []
            elif self.written_parts is not None:
                parts, status = parts[: self.written_parts], 1
            for part in parts:
                *_, key, value = part.split()
                name = ("window", "transition", "animator")[KEYS.index(key)]
                setattr(self, name, value)
            reply = f"uiprobe-exit:{status}\n".encode()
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
