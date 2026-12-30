"""A fake device on which one command writes the clipboard helper's file and
starts the helper.

`ClipAndroid` is a `FakeAndroid` that admits exactly the command `COMMAND`. The
command takes the first `JAR_SIZE` bytes of its input for the file, prints
`PLACED` and then runs the helper on the rest of the same input.
"""

from __future__ import annotations

import contextlib
import re
import threading
from typing import TYPE_CHECKING, Literal

from tests.fake_device import FakeAndroid

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from tests.adbwire.fake_adb_server import FakeAdbServer, Stream, StreamHandler
    from tests.fake_device import Screen

JAR = "/data/local/tmp/uiprobe-clip.jar"
JAR_SIZE = 2990
PLACED = b"uiprobe-placed\n"
# The whole command, typed out: no part of it is taken from stateset, so a change
# of one character there is refused here.
COMMAND = (
    "umask 077; (set -C;"
    " if [ -d /data/local/tmp/oat ] && [ ! -L /data/local/tmp/oat ]; then"
    " chmod go-w /data/local/tmp/oat || exit 1; for d in /data/local/tmp/oat/*; do"
    ' if [ -d "$d" ] && [ ! -L "$d" ]; then chmod go-w "$d" || exit 1; fi; done; fi;'
    " left=0; if [ -L /data/local/tmp/oat ]; then left=1;"
    " elif [ -d /data/local/tmp/oat ]; then"
    " if [ ! -r /data/local/tmp/oat ] || [ ! -x /data/local/tmp/oat ]"
    " || ! ls /data/local/tmp/oat >/dev/null 2>&1; then left=1; else"
    " for d in /data/local/tmp/oat/*; do"
    ' if [ -L "$d" ]; then left=1;'
    ' elif [ -d "$d" ]; then'
    ' if [ ! -r "$d" ] || [ ! -x "$d" ] || ! ls "$d" >/dev/null 2>&1;'
    " then left=1; else"
    " for n in odex vdex art; do"
    ' rm -f "$d/uiprobe-clip.$n" || left=1;'
    ' if [ -e "$d/uiprobe-clip.$n" ]; then left=1; fi; done;'
    " fi; fi; done; fi; fi;"
    " [ $left = 0 ] && rm -f /data/local/tmp/uiprobe-clip.jar"
    " && dd bs=1 count=2990 2>/dev/null >/data/local/tmp/uiprobe-clip.jar)"
    " && echo uiprobe-placed"
    " && CLASSPATH=/data/local/tmp/uiprobe-clip.jar"
    " exec app_process / uiprobe.ClipHelper"
)

type WriteFault = Literal["not written", "silent", "ends", "resets"]


def take(stream: Stream, count: int) -> bytes:
    """Read `count` bytes of the input, fewer only when it ends before that.

    What was received after them stays in the stream for the next reader.
    """
    while len(stream._pending) < count:
        chunk = stream._read(4096)
        if not chunk:
            break
        stream._pending += chunk
    data, stream._pending = stream._pending[:count], stream._pending[count:]
    return data


class ClipAndroid(FakeAndroid):
    """A device whose clipboard helper is written and started by `COMMAND`.

    The old way is closed: neither the start of the helper by itself nor a file
    sent through ``sync:`` is admitted.

    Attributes:
        placed: The helper's files that were written whole, in order.
        placed_hook: Run when the file is written, before `PLACED` is printed.
        write_fault: None, or what goes wrong: ``"not written"`` (the input is
            read, no file is written, the stream ends without a word),
            ``"silent"`` (the file is written, then nothing is printed),
            ``"ends"`` or ``"resets"`` (the stream does that while the file is
            read, and a part of the file stays).
        noise: Printed before `PLACED`.
        late_input: What came after the file while the device was silent.
        ended: Set when the command has ended.
    """

    CLIPBOARD_EXEC_ALLOWED = (re.compile(rf"\A{re.escape(COMMAND)}\Z"),)

    def __init__(
        self,
        server: FakeAdbServer,
        serial: str,
        screens: Sequence[Screen],
        *,
        start: str,
        transport_id: int | None = None,
        vibrator: bool = False,
        helper: StreamHandler | None = None,
    ) -> None:
        """Create the device. `helper` takes the place of the helper that
        `FakeAndroid` plays; it gets the stream once the file is written."""
        self.placed: list[bytes] = []
        self.placed_hook: Callable[[], object] | None = None
        self.write_fault: WriteFault | None = None
        self.noise = b""
        self.late_input = b""
        self.ended = threading.Event()
        self._helper = helper or self._clip_helper
        super().__init__(
            server,
            serial,
            screens,
            start=start,
            transport_id=transport_id,
            clipboard=True,
            vibrator=vibrator,
        )
        # `FakeAndroid` admits files through sync: together with the clipboard.
        server._sync_allowed.discard(serial)
        server.on_stream(serial, COMMAND, self._place_and_run)

    def _place_and_run(self, stream: Stream) -> None:
        """The command as the device runs it."""
        try:
            if self._place(stream):
                self._helper(stream)
        finally:
            self.ended.set()

    def _place(self, stream: Stream) -> bool:
        """Write the file and say so; False when the helper does not run."""
        with self._lock:  # the compiled copies of an earlier run, as in the clean-up
            if self._oat_markers() != b"uiprobe-oat:gone\n":
                return False
        data = take(stream, JAR_SIZE // 2)
        fault = self.write_fault  # read here: a test may set it until it sends
        if fault not in ("ends", "resets"):
            data += take(stream, JAR_SIZE - len(data))
        if fault == "not written":
            return False
        with self._lock:
            self._files[JAR] = data
        if fault == "resets":
            stream.abort()
        if fault in ("ends", "resets"):
            return False
        if len(data) < JAR_SIZE:
            # The input ended. That is no failure for ``dd``: the line comes, and
            # the helper is started on a file that cannot be loaded.
            with contextlib.suppress(ConnectionError):
                stream.send(PLACED + b"Error: no such class: uiprobe.ClipHelper\n")
            return False
        self.placed.append(data)
        if self.placed_hook is not None:
            self.placed_hook()
        if fault == "silent":
            with contextlib.suppress(ConnectionError):
                while more := take(stream, 1):
                    self.late_input += more
            return False
        stream.send(self.noise + PLACED)
        return True
