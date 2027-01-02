"""Tests for `_ClipboardSetMixin`: text on the clipboard through the helper.

The mixin is driven the way a paste route drives it: start the helper, give it
the text, have it clear the clipboard, release its stream. `ClipDevice` adds
the mixin to the reading `Device`; every device is a strict `ClipAndroid`, so a
request it does not expect fails the test. The command that writes the helper's
file and starts it also runs in a real shell here. The removal of the file is in
test_clipboard_cleanup.py.
"""

from __future__ import annotations

import os
import shlex
import shutil
import stat
import subprocess
import sys
import threading
from typing import TYPE_CHECKING, cast

import pytest

from adbguest import clipjar
from adbwire import adb, pin
from adbwire.adb import AdbClient, ExecStream
from adbwire.errors import AdbError, AdbwireError, DeviceNotFoundError, InputFailedError
from stateset import clipboard
from stateset.clipboard import _ClipboardSetMixin, _ClipState
from tests.adbwire.fake_adb_server import Fail
from tests.clip_device import COMMAND, JAR, ClipAndroid
from tests.fake_device import El, Screen
from uiprobe.device import Device

if TYPE_CHECKING:
    import socket
    from collections.abc import Callable, Iterator
    from pathlib import Path

    from adbwire.select import _Dispatch
    from tests.adbwire.conftest import LocalShell
    from tests.adbwire.fake_adb_server import FakeAdbServer, Stream, StreamHandler
    from tests.clip_device import WriteFault

SERIAL = "emulator-5554"
SCREENS = (Screen("main", "com.example.shop/.Main", (El((0, 0, 100, 100), text="A"),)),)
TEXT = "caf\N{LATIN SMALL LETTER E WITH ACUTE} \N{HIRAGANA LETTER A} 'one' $HOME"
PINNED = clipjar.pinned_jar()
IDENTITY = (
    "getprop ro.kernel.qemu; getprop ro.serialno; getprop ro.build.fingerprint;"
    ' echo "$(cat /proc/sys/kernel/random/boot_id 2>/dev/null)"'
)
NEW_BOOT = "11111111-2222-3333-4444-555555555555"
ROUTE = 60.0  # seconds a test gives the whole route
CLIP_NOTE = "the text may remain on the device clipboard: copy something else"
JAR_NOTE = "the helper jar may remain on the device at /data/local/tmp/uiprobe-clip.jar"
CLEARED = {"clip_cleared": True}
HOLDS_TEXT = {"clip_may_hold_text": True}
JAR_LEFT = {"jar_may_remain": True}


class ClipDevice(Device, _ClipboardSetMixin):
    """The reading device with the clipboard methods, for these tests only."""


class Clock:
    """A clock that moves only as a test says: by hand, or by `tick` a reading."""

    def __init__(self) -> None:
        self.now = 1000.0
        self.tick = 0.0

    def __call__(self) -> float:
        seen = self.now
        self.now += self.tick
        return seen


WAIT = "wait for a byte"
END = "end the stream"
RESET = "reset the connection"


class Helper:
    """The device side of the helper's stream: it plays `script` once it has read
    the text, and records what happened.

    Bytes in the script are printed. A `WAIT` needs a real byte: when none comes
    (silence, or the input ended) `starved` is set and the script stops there,
    so what follows is not printed. After the script the helper reads its input
    to the end. `input` is the whole input only when the script ran to its end;
    after `END` or `RESET` it is what was read until then. `played` is the steps
    it did, `error` any exception; `join` fails the test when there is one.
    """

    def __init__(self, *script: bytes | str) -> None:
        self.script = script
        self.text: bytes | None = None
        self.input = b""
        self.played: list[bytes | str] = []
        self.starved = False
        self.error: BaseException | None = None
        self._ended = threading.Event()

    def __call__(self, stream: Stream) -> None:
        try:
            self._run(stream)
        except BaseException as error:  # noqa: BLE001 - kept for join()
            self.error = error
        finally:
            self._ended.set()

    def _run(self, stream: Stream) -> None:
        self.text = stream.read_line()
        if self.text is None:
            return
        self.input = self.text + (b"" if stream.eof else b"\n")
        for step in self.script:
            if isinstance(step, bytes):
                stream.send(step)
            elif step == WAIT:
                byte = self._byte(stream)
                if not byte:
                    self.starved = True
                    return
                self.input += byte
            elif step == RESET:
                self.played.append(step)
                stream.abort()
                return
            else:
                self.played.append(step)
                return
            self.played.append(step)
        self._drain(stream)

    @staticmethod
    def _byte(stream: Stream) -> bytes:
        """One more input byte, or b"" on silence or at the end of the input.

        `Stream.wait_byte` consumes the byte without returning it, and answers
        True at the end of the input; the value is needed here.
        """
        if stream._pending:
            byte, stream._pending = stream._pending[:1], stream._pending[1:]
            return byte
        if stream.eof:
            return b""
        stream._sock.settimeout(5.0)
        try:
            byte = stream._sock.recv(1)
        except TimeoutError:
            return b""
        if not byte:
            stream.eof = True
        return byte

    def _drain(self, stream: Stream) -> None:
        self.input += stream._pending
        stream._pending = b""
        stream._sock.settimeout(5.0)
        while not stream.eof:
            try:
                chunk = stream._sock.recv(4096)
            except (ConnectionResetError, ConnectionAbortedError):
                # A host that closes a socket with unread output resets it.
                break
            if not chunk:
                stream.eof = True
            self.input += chunk

    def join(self) -> None:
        """Wait until the helper is done: its input has ended, or its script has."""
        assert self._ended.wait(5.0), "the helper's input was not closed"
        assert self.error is None, repr(self.error)


class SendFails:
    """Stands in for an `ExecStream`'s socket: `sendall` raises `error`, all else
    (including `close`) is the real socket's."""

    def __init__(self, real: socket.socket, error: OSError) -> None:
        self._real = real
        self._error = error
        self.given: list[bytes] = []

    def sendall(self, data: bytes) -> None:
        self.given.append(data)
        raise self._error

    def __getattr__(self, name: str) -> object:
        return getattr(self._real, name)


def fail_sends(stream: ExecStream, error: OSError) -> SendFails:
    stand_in = SendFails(stream._sock, error)
    stream._sock = cast("socket.socket", stand_in)
    return stand_in


@pytest.fixture(autouse=True)
def _streams_are_closed(
    fake_adb: FakeAdbServer, monkeypatch: pytest.MonkeyPatch
) -> Iterator[None]:
    """Close every stream a test leaves open, also when the test fails.

    It uses `fake_adb` so that this happens before that server stops: the server
    waits for the helper, which waits for the end of its input. On Windows CI
    that wait was seen to last about two minutes.
    """
    assert fake_adb.address
    opened: list[socket.socket] = []
    real = AdbClient.open_exec

    def open_exec(self: AdbClient, *args, **kwargs) -> ExecStream:
        stream = real(self, *args, **kwargs)
        opened.append(stream._sock)
        return stream

    monkeypatch.setattr(AdbClient, "open_exec", open_exec)
    yield
    for sock in opened:
        sock.close()


def clip_android(
    fake_adb: FakeAdbServer, helper: StreamHandler | None = None
) -> ClipAndroid:
    return ClipAndroid(
        fake_adb, SERIAL, SCREENS, start="main", transport_id=7, helper=helper
    )


@pytest.fixture
def android(fake_adb) -> ClipAndroid:
    return clip_android(fake_adb)


@pytest.fixture
def device(android, fake_adb) -> ClipDevice:
    """A pinned device; the requests recorded are those after the pin."""
    assert android.serial == SERIAL
    return pinned(fake_adb)


def pinned(fake_adb: FakeAdbServer) -> ClipDevice:
    device = ClipDevice(adb_server=fake_adb.address, pin=True)
    fake_adb.requests.clear()
    return device


def scripted(
    fake_adb: FakeAdbServer, *script: bytes | str
) -> tuple[ClipDevice, Helper]:
    """A pinned device whose helper plays `script`."""
    helper = Helper(*script)
    clip_android(fake_adb, helper)
    return pinned(fake_adb), helper


def fake_clock(device: ClipDevice, monkeypatch: pytest.MonkeyPatch) -> Clock:
    """Give `device` and the last check on a connection one clock of the test's."""
    clock = Clock()
    device._clock = clock
    monkeypatch.setattr(clipboard, "_monotonic", lambda: clock.now)
    monkeypatch.setattr(pin, "_monotonic", lambda: clock.now)
    return clock


def new_state(device: ClipDevice) -> _ClipState:
    return _ClipState(deadline=device._clock() + ROUTE)


def started(device: ClipDevice) -> tuple[ExecStream, _ClipState]:
    """Start the helper; it has not been given its text yet."""
    state = new_state(device)
    return device._start_helper(device._helper_jar(), state), state


def flags(state: _ClipState) -> tuple[str, bool, bool, bool]:
    return state.step, state.started, state.sent, state.cleared


def left_behind(state: _ClipState) -> tuple[dict[str, object], list[str]]:
    details: dict[str, object] = {}
    notes = ClipDevice._left_behind(state, details)
    return details, notes


def recorded_sends(monkeypatch: pytest.MonkeyPatch) -> list[bytes]:
    """Everything given to a stream to send from now on, whether it went out or not."""
    sent: list[bytes] = []
    real = ExecStream.send

    def send(self: ExecStream, data: bytes) -> None:
        sent.append(data)
        real(self, data)

    monkeypatch.setattr(ExecStream, "send", send)
    return sent


def closed(stream: ExecStream) -> bool:
    return stream._sock.fileno() == -1


def at_proof(android: ClipAndroid, number: int, action: Callable[[], object]) -> None:
    """Run `action` when the device is asked who it is for the `number`th time
    from now, before it answers."""
    asked: list[str] = []

    def answer(command: str) -> bytes:
        asked.append(command)
        if len(asked) == number:
            action()
        return android._identity()

    android.override(IDENTITY, answer)


def failure(step: str, reason: str, **more: object) -> dict[str, object]:
    """The details of an error of the clipboard path, in full."""
    return {
        "command": "type",
        "via": "clipboard",
        "step": step,
        "reason": reason,
    } | more


# --- the good path ---


def test_the_helper_is_placed_started_and_spoken_to_in_this_order(
    device, android, fake_adb
):
    stream, state = started(device)
    device._set_clip(stream, TEXT, state)
    assert android.clipboard == TEXT
    device._clear_clip(stream, state)
    assert android.clipboard == ""
    assert fake_adb.requests == [
        # the device is proven, then one command writes the helper's file and
        # starts the helper
        "host:devices-l",
        "host:transport-id:7",
        f"shell:{IDENTITY}",
        "host:devices-l",
        "host:transport-id:7",
        f"exec:{COMMAND}",
        # the device is proven again before the text; the file, the text and the
        # clear byte are no requests
        "host:devices-l",
        "host:transport-id:7",
        f"shell:{IDENTITY}",
    ]
    assert android.clipboard_log == ["set", "cleared"]
    assert fake_adb.pushes == []


def test_compiled_copies_of_an_earlier_run_go_before_the_helper_starts(device, android):
    android.oat = {"x86/uiprobe-clip.odex", "x86/uiprobe-clip.art", "x86/other.odex"}
    seen: list[set[str]] = []
    android.placed_hook = lambda: seen.append(set(android.oat))
    started(device)
    assert seen == [{"x86/other.odex"}]


@pytest.mark.parametrize("why", ["oat_unlistable", "oat_linked", "oat_rm_denied"])
def test_no_helper_starts_when_a_compiled_copy_may_be_left(
    device, android, monkeypatch, why
):
    android.oat = {"x86/uiprobe-clip.odex"}
    setattr(android, why, True)
    sent = recorded_sends(monkeypatch)
    state = new_state(device)
    with pytest.raises(InputFailedError) as caught:
        device._start_helper(device._helper_jar(), state)
    assert caught.value.details == failure("push", "no_answer")
    assert android.placed == []
    assert android.helper_starts == 0
    device._release(state)
    assert sent == [PINNED]  # and no text
    assert left_behind(state) == (JAR_LEFT, [JAR_NOTE])


def test_the_command_is_this_text_and_takes_the_size_of_the_pinned_jar():
    assert clipboard.HELPER_COMMAND == COMMAND  # typed out in tests/clip_device.py
    assert len(PINNED) == clipboard.HELPER_SIZE
    assert f" count={len(PINNED)} " in COMMAND


def test_the_bytes_before_the_text_are_exactly_the_pinned_jar(fake_adb):
    helper = Helper(b"ok\n", WAIT, b"cleared\n")
    android = clip_android(fake_adb, helper)
    device = pinned(fake_adb)
    stream, state = started(device)
    device._set_clip(stream, TEXT, state)
    device._clear_clip(stream, state)
    device._release(state)
    helper.join()
    assert android.placed == [PINNED]
    assert helper.input == TEXT.encode() + b"\nx"  # nothing between the two


def test_the_text_goes_out_after_the_line_and_the_second_proof(device, monkeypatch):
    # One list in the client's own order, which no delay of the device changes.
    events: list[tuple[str, object]] = []
    real_request = adb._send_request
    real_send = ExecStream.send
    real_read = ExecStream.read_line

    def send_request(sock: socket.socket, request: str) -> str | None:
        if not request.startswith("host:"):
            events.append(("request", request))
        return real_request(sock, request)

    def send(self: ExecStream, data: bytes) -> None:
        events.append(("send", data))
        real_send(self, data)

    def read_line(self: ExecStream, timeout: float | None = None) -> bytes | None:
        line = real_read(self, timeout)
        events.append(("read", line))
        return line

    monkeypatch.setattr(adb, "_send_request", send_request)
    monkeypatch.setattr(ExecStream, "send", send)
    monkeypatch.setattr(ExecStream, "read_line", read_line)
    stream, state = started(device)
    device._set_clip(stream, TEXT, state)
    assert events == [
        ("request", f"shell:{IDENTITY}"),
        ("request", f"exec:{COMMAND}"),
        ("send", PINNED),
        ("read", b"uiprobe-placed"),
        ("request", f"shell:{IDENTITY}"),
        ("send", TEXT.encode() + b"\n"),
        ("read", b"ok"),
    ]


def test_the_helper_gets_the_text_and_one_clear_byte_and_answers_that_byte(fake_adb):
    device, helper = scripted(fake_adb, b"ok\n", WAIT, b"cleared\n")
    stream, state = started(device)
    device._set_clip(stream, TEXT, state)
    device._clear_clip(stream, state)
    device._release(state)  # closes the input: the helper's input ends
    helper.join()
    assert helper.input == TEXT.encode() + b"\n" + b"x"
    assert helper.played == [b"ok\n", WAIT, b"cleared\n"]
    assert helper.starved is False
    assert state.cleared is True


def test_the_text_is_only_on_the_helpers_input(fake_adb):
    helper = Helper(b"ok\n", WAIT, b"cleared\n")
    android = clip_android(fake_adb, helper)
    device = pinned(fake_adb)
    stream, state = started(device)
    device._set_clip(stream, TEXT, state)
    device._clear_clip(stream, state)
    device._release(state)
    helper.join()
    assert helper.input == TEXT.encode() + b"\nx"
    assert TEXT.encode() not in b"".join(fake_adb.wire)
    assert fake_adb.pushes == []
    assert len(android.placed) == 1
    assert TEXT.encode() not in android.placed[0]


def test_the_state_says_how_far_the_route_has_got(device, android):
    state = new_state(device)
    seen = [("new", flags(state))]

    def note(where: str) -> Callable[[], None]:
        return lambda: seen.append((where, flags(state)))

    at_proof(android, 1, note("proof before the command"))
    android.placed_hook = note("file written")
    stream = device._start_helper(device._helper_jar(), state)
    note("started")()
    assert state.stream is stream
    device._set_clip(stream, TEXT, state)
    note("set")()
    device._clear_clip(stream, state)
    note("cleared")()
    assert seen == [
        ("new", ("guard", False, False, False)),
        ("proof before the command", ("push", False, False, False)),
        ("file written", ("push", True, False, False)),
        ("started", ("set_clip", True, True, False)),
        ("set", ("set_clip", True, True, False)),
        ("cleared", ("clear", True, True, True)),
    ]


def test_the_text_does_not_count_as_sent_during_the_proof_before_it(device, android):
    state = new_state(device)
    seen = []
    at_proof(android, 2, lambda: seen.append((flags(state), state.stream is None)))
    device._start_helper(device._helper_jar(), state)
    assert seen == [(("set_clip", True, False, False), False)]


# --- only the pinned helper ---


def test_helper_bytes_that_are_not_the_pinned_ones_are_refused_before_any_contact(
    device, fake_adb, monkeypatch
):
    monkeypatch.setattr(clipjar, "build_jar", lambda: b"not the helper")
    with pytest.raises(InputFailedError) as caught:
        device._helper_jar()
    assert caught.value.details == failure("build", "helper_not_pinned")
    assert caught.value.message == (
        "the clipboard helper built here is not the one uiprobe was tested with,"
        " so it is not sent; nothing was sent"
    )
    assert fake_adb.requests == []


@pytest.mark.parametrize(
    "data",
    [b"not the helper", PINNED[:-1], PINNED + b"x", PINNED[:-1] + b"x", b""],
    ids=["other", "shorter", "longer", "one byte differs", "empty"],
)
def test_other_bytes_are_refused_again_before_the_device_is_changed(
    device, android, fake_adb, data
):
    state = new_state(device)
    with pytest.raises(ValueError, match="not the pinned one"):
        device._start_helper(data, state)
    # Only the proof of the device went out.
    services = [r for r in fake_adb.requests if not r.startswith("host:")]
    assert services == [f"shell:{IDENTITY}"]
    assert android.placed == []
    assert state.stream is None
    assert left_behind(state) == ({}, [])


# --- a step that adb refuses ---


def test_a_refused_command_leaves_the_text_unsent(device, fake_adb):
    fake_adb.fail_request(f"exec:{COMMAND}", "closed")
    state = new_state(device)
    with pytest.raises(AdbError):
        device._start_helper(device._helper_jar(), state)
    assert flags(state) == ("push", True, False, False)
    assert state.stream is None
    assert left_behind(state) == (JAR_LEFT, [JAR_NOTE])


# --- the file is not confirmed as written ---


def assert_no_text_went_out(
    device: ClipDevice, android: ClipAndroid, state: _ClipState, sent: list[bytes]
) -> None:
    """After a start that failed before the line: only the jar was sent, the
    release adds nothing, and the clean-up still works."""
    assert flags(state) == ("push", True, False, False)
    assert left_behind(state) == (JAR_LEFT, [JAR_NOTE])
    stream = state.stream
    assert stream is not None  # kept for the release
    device._release(state)
    assert closed(stream)
    assert state.stream is None
    assert state.cleared is False
    assert sent == [PINNED]
    assert android.ended.wait(5.0)
    assert android.late_input == b""
    assert android.clipboard is None
    assert device._remove_helper() is True
    assert JAR not in android._files


@pytest.mark.parametrize("fault", ["not written", "ends", "resets"])
def test_a_stream_that_ends_before_the_line_is_no_answer(
    device, android, monkeypatch, fault: WriteFault
):
    android.write_fault = fault
    sent = recorded_sends(monkeypatch)
    state = new_state(device)
    before = device.pin_epoch
    with pytest.raises(InputFailedError) as caught:
        device._start_helper(device._helper_jar(), state)
    assert caught.value.details == failure("push", "no_answer")
    assert caught.value.message == "the clipboard helper ended without answering"
    assert device.pin_epoch > before
    assert_no_text_went_out(device, android, state, sent)


def test_a_device_that_does_not_say_the_line_is_a_timeout(device, android, monkeypatch):
    monkeypatch.setattr(clipboard, "HELPER_WRITE_TIMEOUT", 0.1)
    fake_clock(device, monkeypatch)  # a pause of the host is no passed deadline
    android.write_fault = "silent"
    sent = recorded_sends(monkeypatch)
    waits = recorded_waits(monkeypatch)
    state = new_state(device)
    before = device.pin_epoch
    with pytest.raises(InputFailedError) as caught:
        device._start_helper(device._helper_jar(), state)
    assert caught.value.details == failure("push", "helper_timeout")
    assert caught.value.message == "the clipboard helper did not answer in time"
    assert waits == [pytest.approx(0.1)]
    assert device.pin_epoch > before
    assert_no_text_went_out(device, android, state, sent)


def test_the_line_is_not_waited_for_past_the_routes_end(device, android, monkeypatch):
    clock = fake_clock(device, monkeypatch)
    android.write_fault = "silent"
    sent = recorded_sends(monkeypatch)
    waits = recorded_waits(monkeypatch)
    state = _ClipState(deadline=clock.now + 0.1)
    with pytest.raises(InputFailedError) as caught:
        device._start_helper(device._helper_jar(), state)
    assert waits == [pytest.approx(0.1)]
    assert caught.value.details == failure("push", "helper_timeout")
    assert_no_text_went_out(device, android, state, sent)


def test_twenty_other_lines_before_the_line_are_ignored(device, android):
    android.noise = b"SECRET noise\n" * 20
    stream, state = started(device)
    device._set_clip(stream, TEXT, state)
    assert android.clipboard == TEXT


def test_one_other_line_more_is_unexpected_output_and_is_not_shown(
    device, android, monkeypatch
):
    android.noise = b"SECRET noise\n" * 21
    sent = recorded_sends(monkeypatch)
    state = new_state(device)
    with pytest.raises(InputFailedError) as caught:
        device._start_helper(device._helper_jar(), state)
    assert caught.value.details == failure("push", "unexpected_output")
    assert caught.value.message == "the clipboard helper printed unexpected output"
    assert_no_text_went_out(device, android, state, sent)


def test_an_error_line_before_the_line_stops_the_start_and_is_not_shown(
    device, android, monkeypatch
):
    android.noise = b"error: java.lang.SecretException\n"
    sent = recorded_sends(monkeypatch)
    state = new_state(device)
    with pytest.raises(InputFailedError) as caught:
        device._start_helper(device._helper_jar(), state)
    assert caught.value.details == failure("push", "helper_error", helper_error="other")
    assert caught.value.message == "the clipboard helper reported an error"
    assert_no_text_went_out(device, android, state, sent)


@pytest.mark.parametrize(
    "noise",
    [b"uiprobe-placed?\n", b" uiprobe-placed\n", b"ok\n", b"UIPROBE-PLACED\n"],
)
def test_a_line_that_only_resembles_the_line_is_not_taken(device, android, noise):
    android.noise = noise * 21  # the line itself comes one too late
    with pytest.raises(InputFailedError) as caught:
        started(device)
    assert caught.value.details == failure("push", "unexpected_output")


@pytest.mark.parametrize(
    "error", [ConnectionResetError, ConnectionAbortedError, BrokenPipeError]
)
def test_a_jar_that_cannot_be_sent_is_no_answer(device, android, monkeypatch, error):
    given: list[SendFails] = []
    real = ExecStream.send

    def send(self: ExecStream, data: bytes) -> None:
        given.append(fail_sends(self, error("gone")))
        real(self, data)

    monkeypatch.setattr(ExecStream, "send", send)
    state = new_state(device)
    before = device.pin_epoch
    with pytest.raises(InputFailedError) as caught:
        device._start_helper(device._helper_jar(), state)
    assert caught.value.details == failure("push", "no_answer")
    assert device.pin_epoch > before
    assert flags(state) == ("push", True, False, False)
    device._release(state)
    assert [stand_in.given for stand_in in given] == [[PINNED]]
    assert android.placed == []


# --- the device is proven again ---

BOOT_IDS = pytest.mark.parametrize(
    "boot_id", [NEW_BOOT, None], ids=["changed", "unreadable"]
)


def assert_device_changed(error: InputFailedError, step: str) -> None:
    """The whole error in fixed words: nothing in it names a device."""
    assert error.details == failure(step, "device_changed")
    assert error.message == (
        "the device is not the one that was proven (its boot id differs or cannot"
        " be read); nothing more was sent"
    )
    assert str(error) == error.message


@BOOT_IDS
def test_another_boot_id_before_the_command_sends_nothing(
    device, android, fake_adb, boot_id
):
    android.boot_id = boot_id
    state = new_state(device)
    with pytest.raises(InputFailedError) as caught:
        device._start_helper(device._helper_jar(), state)
    assert_device_changed(caught.value, "push")
    assert f"exec:{COMMAND}" not in fake_adb.requests
    assert android.placed == []
    assert flags(state) == ("push", False, False, False)


@BOOT_IDS
def test_another_boot_id_before_the_text_sends_no_text(fake_adb, boot_id):
    helper = Helper(b"ok\n")
    android = clip_android(fake_adb, helper)
    device = pinned(fake_adb)
    at_proof(android, 2, lambda: setattr(android, "boot_id", boot_id))
    state = new_state(device)
    with pytest.raises(InputFailedError) as caught:
        device._start_helper(device._helper_jar(), state)
    assert_device_changed(caught.value, "set_clip")
    assert flags(state) == ("set_clip", True, False, False)
    device._release(state)
    helper.join()
    assert helper.text is None  # its input ended with nothing on it


def test_a_proof_that_adb_refuses_stops_the_route_too(device, android, fake_adb):
    android.override(IDENTITY, Fail("closed"))
    state = new_state(device)
    with pytest.raises(AdbError):
        device._start_helper(device._helper_jar(), state)
    assert f"exec:{COMMAND}" not in fake_adb.requests
    assert state.started is False


# --- the device's transport is renumbered ---


def renumber(fake_adb: FakeAdbServer) -> None:
    fake_adb.devices[0]["transport_id"] = 8


def assert_nothing_went_to_the_new_transport(requests: list[str]) -> None:
    """After a selector for transport 8 no request of a service follows."""
    for selector, after in zip(requests, [*requests[1:], ""], strict=True):
        if selector == "host:transport-id:8":
            assert after.startswith("host:") or after == ""


def test_a_transport_renumbered_after_the_proof_is_refused_before_the_command(
    device, android, fake_adb
):
    # The proof itself runs on transport 7; the next request sees the change.
    at_proof(android, 1, lambda: renumber(fake_adb))
    state = new_state(device)
    with pytest.raises(DeviceNotFoundError) as caught:
        device._start_helper(device._helper_jar(), state)
    assert caught.value.details["reason"] == "pin_not_proven"
    assert not any(request.startswith("exec:") for request in fake_adb.requests)
    assert_nothing_went_to_the_new_transport(fake_adb.requests)
    assert android.placed == []
    assert state.sent is False


def test_a_transport_renumbered_while_the_file_is_written_is_proven_anew(
    device, android, fake_adb
):
    # The stream stays the one it was; the proof before the text is made on the
    # new number, and nothing but the read of the identity goes there.
    android.placed_hook = lambda: renumber(fake_adb)
    stream, state = started(device)
    at = fake_adb.requests.index(f"exec:{COMMAND}")
    after = set(fake_adb.requests[at + 1 :])
    assert after == {"host:devices-l", "host:transport-id:8", f"shell:{IDENTITY}"}
    device._set_clip(stream, TEXT, state)
    assert android.clipboard == TEXT


def test_another_device_on_a_new_transport_gets_no_text(
    device, android, fake_adb, monkeypatch
):
    def replace() -> None:
        renumber(fake_adb)
        android.boot_id = NEW_BOOT

    android.placed_hook = replace
    sent = recorded_sends(monkeypatch)
    state = new_state(device)
    with pytest.raises(InputFailedError) as caught:
        device._start_helper(device._helper_jar(), state)
    assert_device_changed(caught.value, "set_clip")
    assert flags(state) == ("set_clip", True, False, False)
    device._release(state)
    assert sent == [PINNED]
    # What is there now is not the pinned device: it gets no clean-up either.
    assert device._remove_helper() is False
    assert left_behind(state) == (JAR_LEFT, [JAR_NOTE])


# --- what the helper says ---


@pytest.mark.parametrize(
    "name",
    [
        "java.lang.SecurityException",
        "java.lang.NoSuchMethodException",
        "android.os.RemoteException",
    ],
)
def test_a_known_error_class_of_the_helper_is_named(fake_adb, name):
    device, _ = scripted(fake_adb, f"error: {name}\n".encode())
    stream, state = started(device)
    with pytest.raises(InputFailedError) as caught:
        device._set_clip(stream, TEXT, state)
    assert caught.value.details == failure(
        "set_clip", "helper_error", helper_error=name
    )
    assert caught.value.message == "the clipboard helper reported an error"


@pytest.mark.parametrize(
    "name",
    [
        "com.example.SecretException",
        "java.lang.SecurityExceptionSecret",
        "Secret$java.lang.SecurityException",
    ],
)
def test_an_unknown_error_class_of_the_helper_is_shown_as_other(fake_adb, name):
    device, _ = scripted(fake_adb, f"error: {name}\n".encode())
    stream, state = started(device)
    with pytest.raises(InputFailedError) as caught:
        device._set_clip(stream, TEXT, state)
    assert caught.value.details == failure(
        "set_clip", "helper_error", helper_error="other"
    )
    assert "Secret" not in caught.value.message


def test_an_error_while_clearing_leaves_the_text_not_cleared(device, android):
    android.helper_fault = "error_at_clear"
    stream, state = started(device)
    device._set_clip(stream, TEXT, state)
    with pytest.raises(InputFailedError) as caught:
        device._clear_clip(stream, state)
    assert caught.value.details == failure(
        "clear", "helper_error", helper_error="java.lang.SecurityException"
    )
    assert flags(state) == ("clear", True, True, False)


def test_lines_that_only_resemble_an_answer_are_ignored(fake_adb):
    noise = [
        b"", b"OK", b"ok ", b" ok", b"ok ok", b"not ok", b"ok?", b"cleared",
        b"error:", b"error: two words", b"an error: java.lang.Exception", b"\xff\xfe",
    ]  # fmt: skip
    device, _ = scripted(fake_adb, b"\n".join([*noise, b"ok"]) + b"\nnext\n")
    stream, state = started(device)
    device._set_clip(stream, TEXT, state)
    assert stream.read_line(5.0) == b"next"  # the real answer was the one taken


def test_lines_that_only_begin_like_the_clear_answer_are_ignored(fake_adb):
    device, _ = scripted(
        fake_adb, b"ok\n", WAIT, b"cleared?\ncleared extra\ncleared\nnext\n"
    )
    stream, state = started(device)
    device._set_clip(stream, TEXT, state)
    device._clear_clip(stream, state)
    assert stream.read_line(5.0) == b"next"


def test_an_answer_with_a_carriage_return_is_taken(fake_adb):
    device, _ = scripted(fake_adb, b"ok\r\n", WAIT, b"cleared\r\n")
    stream, state = started(device)
    device._set_clip(stream, TEXT, state)
    device._clear_clip(stream, state)
    assert state.cleared is True


def test_twenty_lines_of_noise_are_ignored(fake_adb):
    device, _ = scripted(fake_adb, b"SECRET noise\n" * 20 + b"ok\nnext\n")
    stream, state = started(device)
    device._set_clip(stream, TEXT, state)
    assert stream.read_line(5.0) == b"next"


def test_one_line_of_noise_more_is_unexpected_output_and_is_not_shown(fake_adb):
    device, _ = scripted(fake_adb, b"SECRET noise\n" * 21 + b"ok\n")
    stream, state = started(device)
    with pytest.raises(InputFailedError) as caught:
        device._set_clip(stream, TEXT, state)
    assert caught.value.details == failure("set_clip", "unexpected_output")
    assert caught.value.message == "the clipboard helper printed unexpected output"


# --- a helper that does not answer ---


def test_a_silent_helper_is_a_timeout(fake_adb, monkeypatch):
    device, _ = scripted(fake_adb)
    fake_clock(device, monkeypatch)  # a pause of the host is no passed deadline
    stream, state = started(device)
    before = device.pin_epoch
    with pytest.raises(InputFailedError) as caught:
        device._helper_said(stream, "ok", "set_clip", 0.1, state)
    assert caught.value.details == failure("set_clip", "helper_timeout")
    assert caught.value.message == "the clipboard helper did not answer in time"
    assert device.pin_epoch > before


@pytest.mark.parametrize("ending", [END, RESET])
def test_a_stream_that_ends_or_resets_is_no_answer_and_moves_the_pin_epoch(
    fake_adb, ending
):
    device, helper = scripted(fake_adb, ending)
    stream, state = started(device)
    before = device.pin_epoch
    with pytest.raises(InputFailedError) as caught:
        device._set_clip(stream, TEXT, state)
    assert caught.value.details == failure("set_clip", "no_answer")
    assert caught.value.message == "the clipboard helper ended without answering"
    assert device.pin_epoch > before
    helper.join()
    assert helper.played == [ending]
    # The proof is stale: nothing that changes the device goes out until the
    # device is proven again.
    with pytest.raises(DeviceNotFoundError) as refused:
        change(device, device._dispatch(state, state.deadline))
    assert refused.value.details["reason"] == "pin_not_proven"
    assert "shell:wm size" not in fake_adb.requests
    device.check_pin(emulator=True)
    change(device, device._dispatch(state, state.deadline))
    assert fake_adb.requests[-1] == "shell:wm size"


RESET_ERRORS = [ConnectionResetError, ConnectionAbortedError, BrokenPipeError]
RESETS = pytest.mark.parametrize("error", RESET_ERRORS, ids=lambda e: e.__name__)


@RESETS
def test_a_send_on_a_stream_that_is_gone_is_no_answer_and_moves_the_pin_epoch(
    fake_adb, error
):
    device, _ = scripted(fake_adb, b"ok\n")
    stream, state = started(device)
    fail_sends(stream, error("gone"))
    before = device.pin_epoch
    with pytest.raises(InputFailedError) as caught:
        device._set_clip(stream, TEXT, state)
    assert caught.value.details == failure("set_clip", "no_answer")
    assert device.pin_epoch > before


def test_another_adb_error_while_waiting_propagates_and_moves_the_pin_epoch(
    fake_adb, monkeypatch
):
    device, _ = scripted(fake_adb, b"x" * 5000)  # a line over the stream's limit
    sent = recorded_sends(monkeypatch)
    stream, state = started(device)
    before = device.pin_epoch
    with pytest.raises(AdbError, match="a line over 4096 bytes"):
        device._set_clip(stream, TEXT, state)
    assert device.pin_epoch > before
    assert_released_with_a_clear(device, stream, state)
    assert sent == [PINNED, TEXT.encode() + b"\n", b"x"]


def test_another_adb_error_while_sending_propagates_and_moves_the_pin_epoch(fake_adb):
    device, _ = scripted(fake_adb, b"ok\n")
    stream, state = started(device)
    # No reset: not a helper that ended.
    stand_in = fail_sends(stream, OSError("other"))
    before = device.pin_epoch
    with pytest.raises(AdbError, match="sending to the adb server failed") as caught:
        device._set_clip(stream, TEXT, state)
    assert "reason" not in caught.value.details
    assert device.pin_epoch > before
    assert_released_with_a_clear(device, stream, state)
    assert stand_in.given == [TEXT.encode() + b"\n", b"x"]


def assert_released_with_a_clear(
    device: ClipDevice, stream: ExecStream, state: _ClipState
) -> None:
    """After a failed set the text may be there: it is reported, not forgotten."""
    device._release(state)
    assert closed(stream)
    assert left_behind(state) == (HOLDS_TEXT | JAR_LEFT, [CLIP_NOTE, JAR_NOTE])


# --- how long the helper may take ---


@pytest.mark.parametrize(
    ("timeout", "until", "deadline"),
    [
        (20.0, None, 2000.0),
        (500.0, 1020.0, 2000.0),
        (500.0, None, 1020.0),
        (500.0, 2000.0, 1020.0),
    ],
    ids=["timeout", "until", "route before timeout", "route before until"],
)
def test_lines_do_not_extend_the_wait_past_its_end(
    fake_adb, monkeypatch, timeout, until, deadline
):
    """The wait starts at second 1000 and ends at second 1020 in each case; the
    clock moves 6 s at each reading, so the ``ok`` after the noise is too late."""
    device, _ = scripted(fake_adb, b"noise\n" * 10 + b"ok\n")
    stream, state = started(device)
    device._send_stream(stream, b"text\n", "set_clip")
    clock = fake_clock(device, monkeypatch)
    clock.tick = 6.0
    state.deadline = deadline
    with pytest.raises(InputFailedError) as caught:
        device._helper_said(stream, "ok", "set_clip", timeout, state, until=until)
    assert caught.value.details == failure("set_clip", "deadline")
    assert caught.value.message == "the paste took longer than its time limit"
    assert clock.now <= 1030.0


def test_a_silent_helper_is_not_waited_for_past_the_routes_end(fake_adb, monkeypatch):
    device, _ = scripted(fake_adb)
    stream, state = started(device)
    clock = fake_clock(device, monkeypatch)
    state.deadline = clock.now + 0.1
    waits = recorded_waits(monkeypatch)
    with pytest.raises(InputFailedError) as caught:
        device._set_clip(stream, TEXT, state)
    assert waits == [pytest.approx(0.1)]
    assert caught.value.details == failure("set_clip", "helper_timeout")


def paused_reads(monkeypatch: pytest.MonkeyPatch, clock: Clock, pause: float) -> None:
    """Let `pause` seconds pass between each read of a line and its use."""
    real = ExecStream.read_line

    def read_line(self: ExecStream, timeout: float | None = None) -> bytes | None:
        line = real(self, timeout)
        clock.now += pause
        return line

    monkeypatch.setattr(ExecStream, "read_line", read_line)


@pytest.mark.parametrize("pause", [10.0, 11.0], ids=["at the end", "after it"])
def test_a_placed_line_read_too_late_is_a_timeout(device, android, monkeypatch, pause):
    clock = fake_clock(device, monkeypatch)
    sent = recorded_sends(monkeypatch)
    paused_reads(monkeypatch, clock, pause)
    state = new_state(device)
    before = device.pin_epoch
    with pytest.raises(InputFailedError) as caught:
        device._start_helper(device._helper_jar(), state)
    assert caught.value.details == failure("push", "helper_timeout")
    assert caught.value.message == "the clipboard helper did not answer in time"
    assert device.pin_epoch > before
    assert_no_text_went_out(device, android, state, sent)


@pytest.mark.parametrize("pause", [20.0, 21.0], ids=["at the end", "after it"])
def test_an_ok_read_too_late_is_a_timeout_and_the_text_is_cleared(
    device, android, monkeypatch, pause
):
    clock = fake_clock(device, monkeypatch)
    stream, state = started(device)
    paused_reads(monkeypatch, clock, pause)
    before = device.pin_epoch
    with pytest.raises(InputFailedError) as caught:
        device._set_clip(stream, TEXT, state)
    assert caught.value.details == failure("set_clip", "helper_timeout")
    assert device.pin_epoch > before
    device._release(state)
    assert state.cleared is True
    assert android.clipboard == ""


def test_an_answer_read_just_in_time_is_taken(device, monkeypatch):
    clock = fake_clock(device, monkeypatch)
    paused_reads(monkeypatch, clock, 9.9)
    stream, state = started(device)
    device._set_clip(stream, TEXT, state)
    assert flags(state) == ("set_clip", True, True, False)


def test_a_cleared_that_is_read_late_still_says_that_the_text_is_gone(
    device, android, monkeypatch
):
    clock = fake_clock(device, monkeypatch)
    stream, state = started(device)
    device._set_clip(stream, TEXT, state)
    paused_reads(monkeypatch, clock, 2 * ROUTE)
    device._clear_clip(stream, state)
    assert state.cleared is True
    assert android.clipboard == ""


def recorded_waits(monkeypatch: pytest.MonkeyPatch) -> list[float | None]:
    """The time each read of the helper's output may take, as it is asked for."""
    waits: list[float | None] = []
    real = ExecStream.read_line

    def read_line(self: ExecStream, timeout: float | None = None) -> bytes | None:
        waits.append(timeout)
        return real(self, timeout)

    monkeypatch.setattr(ExecStream, "read_line", read_line)
    return waits


def test_the_device_has_10_s_to_write_20_s_to_set_and_10_s_to_clear(
    device, monkeypatch
):
    fake_clock(device, monkeypatch)
    waits = recorded_waits(monkeypatch)
    stream, state = started(device)
    device._set_clip(stream, TEXT, state)
    device._clear_clip(stream, state)
    assert waits == [10.0, 20.0, 10.0]


def test_the_helper_has_3_s_to_clear_when_it_is_released(device, monkeypatch):
    fake_clock(device, monkeypatch)
    waits = recorded_waits(monkeypatch)
    stream, state = started(device)
    device._set_clip(stream, TEXT, state)
    device._release(state)
    assert waits == [10.0, 20.0, 3.0]


# --- the route's deadline ---


def test_nothing_is_sent_once_the_time_is_up(device, fake_adb, monkeypatch):
    clock = fake_clock(device, monkeypatch)
    state = _ClipState(deadline=clock.now)  # reached, not yet passed
    with pytest.raises(InputFailedError) as caught:
        device._start_helper(device._helper_jar(), state)
    assert caught.value.details == failure("push", "deadline")
    assert caught.value.message == "the paste took longer than its time limit"
    assert fake_adb.requests == []
    assert state.started is False


def test_a_slow_proof_does_not_carry_the_command_past_the_deadline(
    device, android, fake_adb, monkeypatch
):
    clock = fake_clock(device, monkeypatch)
    at_proof(android, 1, lambda: setattr(clock, "now", clock.now + ROUTE))
    with pytest.raises(DeviceNotFoundError) as caught:
        device._start_helper(device._helper_jar(), new_state(device))
    assert caught.value.details["reason"] == "send_stopped"
    assert f"exec:{COMMAND}" not in fake_adb.requests


def test_an_answer_just_in_time_does_not_carry_the_text_past_the_deadline(
    device, fake_adb, monkeypatch
):
    clock = fake_clock(device, monkeypatch)
    real = device._helper_said

    def helper_said(*args, **kwargs) -> None:
        real(*args, **kwargs)
        clock.now += ROUTE  # the line was taken in time, then the time ran out

    monkeypatch.setattr(device, "_helper_said", helper_said)
    state = new_state(device)
    with pytest.raises(InputFailedError) as caught:
        device._start_helper(device._helper_jar(), state)
    assert caught.value.details == failure("set_clip", "deadline")
    assert fake_adb.requests[-1] == f"exec:{COMMAND}"  # no second proof either
    assert state.sent is False


def test_a_slow_answer_to_the_command_does_not_carry_the_jar_past_the_deadline(
    device, android, fake_adb, monkeypatch
):
    clock = fake_clock(device, monkeypatch)
    real = device._client.open_exec

    def open_exec(*args, **kwargs) -> ExecStream:
        stream = real(*args, **kwargs)
        clock.now += ROUTE  # the command is accepted, its answer was slow
        return stream

    monkeypatch.setattr(device._client, "open_exec", open_exec)
    sent = recorded_sends(monkeypatch)
    state = new_state(device)
    with pytest.raises(InputFailedError) as caught:
        device._start_helper(device._helper_jar(), state)
    assert caught.value.details == failure("push", "deadline")
    assert f"exec:{COMMAND}" in fake_adb.requests
    assert sent == []
    assert flags(state) == ("push", True, False, False)
    stream = state.stream
    assert stream is not None
    device._release(state)
    assert closed(stream)
    assert sent == []
    assert android.placed == []


def test_a_slow_connection_does_not_carry_the_command_past_the_deadline(
    device, android, fake_adb, monkeypatch
):
    clock = fake_clock(device, monkeypatch)
    late = [0.0]
    # Only the check on the connection sees the time the connection took.
    monkeypatch.setattr(pin, "_monotonic", lambda: clock.now + late[0])
    at_proof(android, 1, lambda: late.append(late.pop() + ROUTE))
    state = new_state(device)
    with pytest.raises(DeviceNotFoundError) as caught:
        device._start_helper(device._helper_jar(), state)
    assert caught.value.details["reason"] == "send_stopped"
    assert f"exec:{COMMAND}" not in fake_adb.requests
    assert state.sent is False


def test_a_slow_proof_does_not_carry_the_text_past_the_deadline(fake_adb, monkeypatch):
    helper = Helper(b"ok\n")
    android = clip_android(fake_adb, helper)
    device = pinned(fake_adb)
    clock = fake_clock(device, monkeypatch)
    at_proof(android, 2, lambda: setattr(clock, "now", clock.now + ROUTE))
    state = new_state(device)
    with pytest.raises(InputFailedError) as caught:
        device._start_helper(device._helper_jar(), state)
    assert caught.value.details == failure("set_clip", "deadline")
    assert state.sent is False
    device._release(state)
    helper.join()
    assert helper.text is None


# --- the last check of a request ---


def change(device: ClipDevice, dispatch: _Dispatch) -> bytes:
    """Send one harmless command the way a request that changes the device goes."""
    return device._call(
        lambda pin, guard=None: device._client.shell(
            SERIAL, "wm size", _before_send=guard, **pin
        ),
        strict=True,
        changing=True,
        dispatch=dispatch,
    )


TIME_LIMITS = pytest.mark.parametrize(
    ("until", "deadline"),
    [(1010.0, 1060.0), (1060.0, 1010.0)],
    ids=["its own time", "the route's end"],
)


def two_clocks(device: ClipDevice, monkeypatch: pytest.MonkeyPatch) -> Clock:
    """A device's clock that is 500 s behind the one the last check reads."""
    clock = fake_clock(device, monkeypatch)
    monkeypatch.setattr(clipboard, "_monotonic", lambda: clock.now + 500.0)
    monkeypatch.setattr(pin, "_monotonic", lambda: clock.now + 500.0)
    return clock


@TIME_LIMITS
def test_a_request_goes_out_before_the_earlier_of_its_limits(
    device, monkeypatch, until, deadline
):
    clock = two_clocks(device, monkeypatch)
    dispatch = device._dispatch(_ClipState(deadline=deadline), until)
    clock.now = 1009.0
    assert change(device, dispatch) == b"Physical size: 320x640\n"


@TIME_LIMITS
def test_a_request_is_not_written_at_the_earlier_of_its_limits(
    device, fake_adb, monkeypatch, until, deadline
):
    clock = two_clocks(device, monkeypatch)
    dispatch = device._dispatch(_ClipState(deadline=deadline), until)
    clock.now = 1010.0
    with pytest.raises(DeviceNotFoundError) as caught:
        change(device, dispatch)
    assert caught.value.details["reason"] == "send_stopped"
    assert "shell:wm size" not in fake_adb.requests


def test_an_epoch_that_moved_stops_a_request_though_the_device_is_proven_again(
    fake_adb,
):
    device, _ = scripted(fake_adb, END)
    stream, state = started(device)
    dispatch = device._dispatch(state, state.deadline, device.pin_epoch)
    with pytest.raises(InputFailedError):
        device._set_clip(stream, TEXT, state)  # the stream ends: the epoch moves
    device.check_pin(emulator=True)
    with pytest.raises(DeviceNotFoundError) as caught:
        change(device, dispatch)
    assert caught.value.details["reason"] == "pin_not_proven"
    assert "shell:wm size" not in fake_adb.requests


def test_each_change_is_checked_on_its_connection_right_before_it_is_sent(
    device, monkeypatch
):
    # One list in the client's own order. The server's log will not do: it can
    # lag behind the client, so a check made after the write could still pass.
    events: list[tuple[object, ...]] = []
    real_send = adb._send_request
    real_guard = ClipDevice._dispatch_guard

    def send_request(sock: socket.socket, request: str) -> str | None:
        events.append(("write", sock, request))
        answer = real_send(sock, request)
        events.append(("answered", sock, request))
        return answer

    def guard(
        self: ClipDevice, epoch: int, dispatch: _Dispatch | None
    ) -> Callable[[], None]:
        check = real_guard(self, epoch, dispatch)

        def run() -> None:
            events.append(("check",))
            check()

        return run

    monkeypatch.setattr(adb, "_send_request", send_request)
    monkeypatch.setattr(ClipDevice, "_dispatch_guard", guard)
    stream, state = started(device)
    device._set_clip(stream, TEXT, state)
    device._release(state)
    assert device._remove_helper() is True
    services = [f"exec:{COMMAND}", f"shell:{device._cleanup_command()}"]
    checks = [at for at, event in enumerate(events) if event == ("check",)]
    selector = "host:transport-id:7"
    for at, service in zip(checks, services, strict=True):
        # The check is given no socket: it is that of the connection just
        # selected, and the request has to go out on the same one.
        sock = events[at - 1][1]
        assert events[at - 2 : at + 2] == [
            ("write", sock, selector),
            ("answered", sock, selector),
            ("check",),
            ("write", sock, service),
        ]
    # Neither of the two went out a second time, unchecked.
    written = [event[2] for event in events if event[0] == "write"]
    assert [written.count(service) for service in services] == [1, 1]


def test_a_proof_lost_after_the_selection_stops_the_change(
    device, fake_adb, monkeypatch
):
    # The removal, the second change, is in test_clipboard_cleanup.py.
    changes: list[int] = []
    real_send = adb._send_request
    real_guard = ClipDevice._dispatch_guard

    def guard(
        self: ClipDevice, epoch: int, dispatch: _Dispatch | None
    ) -> Callable[[], None]:
        changes.append(epoch)  # the next selection is that of a change
        return real_guard(self, epoch, dispatch)

    def send_request(sock: socket.socket, request: str) -> str | None:
        answer = real_send(sock, request)
        if changes and request.startswith("host:transport"):
            device._epoch += 1
        return answer

    monkeypatch.setattr(ClipDevice, "_dispatch_guard", guard)
    monkeypatch.setattr(adb, "_send_request", send_request)
    with pytest.raises(DeviceNotFoundError) as caught:
        started(device)
    assert caught.value.details["reason"] == "pin_not_proven"
    assert f"exec:{COMMAND}" not in fake_adb.requests
    assert fake_adb.requests[-1] == "host:transport-id:7"


def test_a_request_with_the_current_epoch_goes_out(device):
    state = new_state(device)
    dispatch = device._dispatch(state, state.deadline, device.pin_epoch)
    assert change(device, dispatch) == b"Physical size: 320x640\n"


# --- the release of the stream ---


def test_the_release_has_a_text_that_was_sent_cleared(device, android):
    stream, state = started(device)
    device._set_clip(stream, TEXT, state)
    device._release(state)
    assert android.clipboard_log == ["set", "cleared"]
    assert state.cleared is True
    assert state.stream is None
    assert closed(stream)


def test_the_release_clears_after_the_routes_deadline_too(device, android, monkeypatch):
    clock = fake_clock(device, monkeypatch)
    stream, state = started(device)
    device._set_clip(stream, TEXT, state)
    clock.now += 2 * ROUTE
    device._release(state)
    assert state.cleared is True
    assert android.clipboard == ""


def test_the_release_sends_no_second_clear_byte(fake_adb):
    device, helper = scripted(fake_adb, b"ok\n", WAIT, b"cleared\n")
    stream, state = started(device)
    device._set_clip(stream, TEXT, state)
    device._clear_clip(stream, state)
    device._release(state)
    helper.join()
    assert helper.input == TEXT.encode() + b"\nx"
    assert state.cleared is True
    assert closed(stream)


def test_the_release_sends_nothing_when_no_text_was_sent(fake_adb):
    device, helper = scripted(fake_adb, b"ok\n")
    stream, _ = started(device)
    state = _ClipState(stream=stream, started=True)
    device._release(state)
    helper.join()
    assert helper.text is None
    assert helper.input == b""
    assert state.cleared is False
    assert closed(stream)


def test_the_release_without_a_stream_does_nothing(device, fake_adb):
    state = _ClipState(started=True)
    device._release(state)
    assert state == _ClipState(started=True)
    assert fake_adb.requests == []


def recorded_raises(monkeypatch: pytest.MonkeyPatch) -> list[AdbwireError]:
    """The exceptions `_helper_said` raised, as the host side saw them."""
    raised: list[AdbwireError] = []
    real = ClipDevice._helper_said

    def helper_said(self: ClipDevice, *args, **kwargs) -> None:
        try:
            real(self, *args, **kwargs)
        except AdbwireError as error:
            raised.append(error)
            raise

    monkeypatch.setattr(ClipDevice, "_helper_said", helper_said)
    return raised


@pytest.mark.parametrize(
    ("answer", "reason"),
    [
        ((WAIT, b"error: java.lang.SecurityException\n"), "helper_error"),
        ((WAIT, b"noise\n" * 21), "unexpected_output"),
        ((WAIT, b"ok\n", END), "no_answer"),
        ((WAIT, END), "no_answer"),
        ((WAIT, RESET), "no_answer"),
        ((WAIT,), "helper_timeout"),
    ],
    ids=["error", "noise", "another word", "end", "reset", "silence"],
)
def test_a_release_without_the_helpers_word_raises_nothing_and_claims_nothing(
    fake_adb, monkeypatch, answer, reason
):
    if answer == (WAIT,):  # the only case that waits out the whole time
        monkeypatch.setattr(clipboard, "CLEANUP_CLEAR_TIMEOUT", 0.1)
    device, helper = scripted(fake_adb, b"ok\n", *answer)
    fake_clock(device, monkeypatch)  # a pause of the host is no passed deadline
    stream, state = started(device)
    device._set_clip(stream, TEXT, state)
    raised = recorded_raises(monkeypatch)
    device._release(state)
    helper.join()
    assert helper.played == [b"ok\n", *answer]
    assert helper.input == TEXT.encode() + b"\nx"
    assert [error.details["reason"] for error in raised] == [reason]
    assert state.cleared is False
    assert state.stream is None
    assert closed(stream)


@pytest.mark.parametrize(
    "error", [*RESET_ERRORS, OSError], ids=lambda error: error.__name__
)
def test_a_release_that_cannot_send_raises_nothing_and_claims_nothing(
    fake_adb, monkeypatch, error
):
    device, _ = scripted(fake_adb, b"ok\n")
    stream, state = started(device)
    device._set_clip(stream, TEXT, state)
    stand_in = fail_sends(stream, error("gone"))
    waits = recorded_waits(monkeypatch)
    before = device.pin_epoch
    device._release(state)
    assert stand_in.given == [b"x"]
    assert waits == []  # nothing is read after the failed send
    assert state.cleared is False
    assert state.stream is None
    assert device.pin_epoch > before
    assert closed(stream)


@pytest.mark.parametrize("step", ["set_clip", "paste", "clear", "verify"])
def test_the_release_clears_whatever_step_the_route_is_in(device, android, step):
    stream, state = started(device)
    device._set_clip(stream, TEXT, state)
    state.step = step
    device._release(state)
    assert android.clipboard_log == ["set", "cleared"]
    assert state.cleared is True
    assert closed(stream)


@pytest.mark.parametrize(
    ("script", "reason", "more", "cleared"),
    [
        ((WAIT, b"cleared\n"), "helper_timeout", {}, True),
        ((WAIT,), "helper_timeout", {}, False),
        (
            (b"error: java.lang.SecurityException\n", END),
            "helper_error",
            {"helper_error": "java.lang.SecurityException"},
            False,
        ),
        ((END,), "no_answer", {}, False),
    ],
    ids=["silent then cleared", "silent", "error", "ends"],
)
def test_a_set_that_fails_before_ok_still_has_the_text_cleared_if_it_can_be(
    fake_adb, monkeypatch, script, reason, more, cleared
):
    # Short only where the wait runs out: an answer that comes has the full time.
    if reason == "helper_timeout":
        monkeypatch.setattr(clipboard, "HELPER_START_TIMEOUT", 0.1)
    if not cleared:
        monkeypatch.setattr(clipboard, "CLEANUP_CLEAR_TIMEOUT", 0.1)
    device, helper = scripted(fake_adb, *script)
    fake_clock(device, monkeypatch)  # a pause of the host is no passed deadline
    sent = recorded_sends(monkeypatch)
    stream, state = started(device)
    with pytest.raises(InputFailedError) as caught:
        device._set_clip(stream, TEXT, state)
    assert caught.value.details == failure("set_clip", reason, **more)
    assert state.sent is True
    device._release(state)
    helper.join()
    assert sent == [PINNED, TEXT.encode() + b"\n", b"x"]
    assert state.cleared is cleared
    assert state.stream is None
    assert closed(stream)
    if cleared:
        assert left_behind(state) == (CLEARED | JAR_LEFT, [JAR_NOTE])
        assert helper.played == [WAIT, b"cleared\n"]
    else:
        assert left_behind(state) == (HOLDS_TEXT | JAR_LEFT, [CLIP_NOTE, JAR_NOTE])


def test_a_stream_that_fails_to_close_raises_nothing(device, android, monkeypatch):
    real = ExecStream.close
    calls: list[ExecStream] = []

    def close(self: ExecStream) -> None:
        calls.append(self)
        real(self)
        msg = "close failed"
        raise OSError(msg)

    monkeypatch.setattr(ExecStream, "close", close)
    stream, state = started(device)
    device._set_clip(stream, TEXT, state)
    device._release(state)
    assert calls == [stream]
    assert state.stream is None
    assert state.cleared is True
    assert android.clipboard == ""


def test_an_interrupt_during_the_release_still_closes_the_stream(fake_adb, monkeypatch):
    device, _ = scripted(fake_adb, b"ok\n")
    stream, state = started(device)
    device._set_clip(stream, TEXT, state)

    def read_line(_self: ExecStream, _timeout: float | None = None) -> bytes | None:
        raise KeyboardInterrupt

    monkeypatch.setattr(ExecStream, "read_line", read_line)
    with pytest.raises(KeyboardInterrupt):
        device._release(state)
    assert state.cleared is False
    assert closed(stream)


def test_a_second_release_sends_and_claims_nothing(fake_adb, monkeypatch):
    monkeypatch.setattr(clipboard, "CLEANUP_CLEAR_TIMEOUT", 0.1)
    device, helper = scripted(fake_adb, b"ok\n", WAIT)
    sends: list[bytes] = []
    closes: list[ExecStream] = []
    direct: list[bytes] = []
    send_stream = ClipDevice._send_stream
    close = ExecStream.close
    send = ExecStream.send

    def spy_direct(self: ExecStream, data: bytes) -> None:
        direct.append(data)
        send(self, data)

    def spy_send(self: ClipDevice, stream: ExecStream, data: bytes, step: str) -> None:
        sends.append(data)
        send_stream(self, stream, data, step)

    def spy_close(self: ExecStream) -> None:
        closes.append(self)
        close(self)

    monkeypatch.setattr(ClipDevice, "_send_stream", spy_send)
    monkeypatch.setattr(ExecStream, "close", spy_close)
    monkeypatch.setattr(ExecStream, "send", spy_direct)
    stream, state = started(device)
    device._set_clip(stream, TEXT, state)
    device._release(state)
    after = (list(sends), list(closes), list(direct), device.pin_epoch)
    assert after[0] == [PINNED, TEXT.encode() + b"\n", b"x"]
    assert after[1] == [stream]
    assert after[2] == after[0]
    device._release(state)
    assert (sends, closes, direct, device.pin_epoch) == after
    helper.join()
    assert helper.input == TEXT.encode() + b"\nx"  # one clear byte
    assert state.cleared is False


@pytest.mark.parametrize(
    ("tail", "reason", "more", "cleared"),
    [
        (
            (b"error: java.lang.SecurityException\n", END),
            "helper_error",
            {"helper_error": "java.lang.SecurityException"},
            False,
        ),
        ((WAIT, b"cleared\n"), "helper_timeout", {}, True),
    ],
    ids=["ends", "answer lost"],
)
def test_a_release_clears_again_after_a_clear_that_failed(
    fake_adb, monkeypatch, tail, reason, more, cleared
):
    if reason == "helper_timeout":
        monkeypatch.setattr(clipboard, "HELPER_CLEAR_TIMEOUT", 0.1)
    # In the lost case the helper reads the first clear byte and prints nothing
    # until the next one.
    device, helper = scripted(fake_adb, b"ok\n", WAIT, *tail)
    fake_clock(device, monkeypatch)  # a pause of the host is no passed deadline
    sent = recorded_sends(monkeypatch)
    stream, state = started(device)
    device._set_clip(stream, TEXT, state)
    with pytest.raises(InputFailedError) as caught:
        device._clear_clip(stream, state)
    assert caught.value.details == failure("clear", reason, **more)
    assert state.cleared is False
    device._release(state)
    helper.join()
    assert sent == [PINNED, TEXT.encode() + b"\n", b"x", b"x"]
    assert closed(stream)
    assert state.stream is None
    assert state.cleared is cleared
    expected = (CLEARED, [JAR_NOTE]) if cleared else (HOLDS_TEXT, [CLIP_NOTE, JAR_NOTE])
    assert left_behind(state) == (expected[0] | JAR_LEFT, expected[1])
    assert helper.played == [b"ok\n", WAIT, *tail]
    if cleared:
        assert helper.input == TEXT.encode() + b"\nxx"


# --- what may remain on the device ---


@pytest.mark.parametrize(
    ("sent", "cleared", "jar_removed", "details", "notes"),
    [
        (False, False, False, JAR_LEFT, [JAR_NOTE]),
        (False, False, True, {}, []),
        (False, True, False, JAR_LEFT, [JAR_NOTE]),
        (False, True, True, {}, []),
        (True, False, False, HOLDS_TEXT | JAR_LEFT, [CLIP_NOTE, JAR_NOTE]),
        (True, False, True, HOLDS_TEXT, [CLIP_NOTE]),
        (True, True, False, CLEARED | JAR_LEFT, [JAR_NOTE]),
        (True, True, True, CLEARED, []),
    ],
)
def test_what_may_remain_once_the_command_began(
    sent, cleared, jar_removed, details, notes
):
    state = _ClipState(
        started=True, sent=sent, cleared=cleared, jar_removed=jar_removed
    )
    given: dict[str, object] = {"step": "push"}
    assert ClipDevice._left_behind(state, given) == notes
    assert given == {"step": "push"} | details


@pytest.mark.parametrize("jar_removed", [False, True])
@pytest.mark.parametrize("cleared", [False, True])
@pytest.mark.parametrize("sent", [False, True])
def test_nothing_remains_when_the_command_never_began(sent, cleared, jar_removed):
    state = _ClipState(sent=sent, cleared=cleared, jar_removed=jar_removed)
    given: dict[str, object] = {"step": "push"}
    assert ClipDevice._left_behind(state, given) == []
    assert given == {"step": "push"}


# --- the command in a real shell ---


REAL_SHELL = pytest.mark.skipif(sys.platform == "win32", reason="runs /bin/sh")


def run_in_sh(
    shell: LocalShell,
    path: Path,
    *,
    removes: bool = True,
    writes: bool = True,
    chmod: str | None = None,
    given: bytes = PINNED + TEXT.encode() + b"\nx",
) -> tuple[list[bytes], bytes | None]:
    """Run the command with ``/bin/sh -c`` for a file at `path`, with `given` (the
    jar and the text) on its input; return the lines it printed and what was left
    of the input for the helper (None when it was not started).

    Only the path of the file and the folder ``oat`` (here next to `path`) differ
    from the command that a device gets. The programs it can find are links to the
    real ``dd``, ``rm``, ``ls``, ``chmod`` and ``cat``, and an ``app_process`` that
    notes how it was called and copies its input. With `removes` False, ``rm`` does
    nothing and says that all is well; with `writes` False, ``dd`` writes a part of
    the file and fails; `chmod`, when given, is the text of a stand-in for ``chmod``.
    """
    directory = shell.directory
    rest = directory.parent / "rest"
    programs = [
        "cat",
        "ls",
        *(["chmod"] if chmod is None else []),
        *(["rm"] if removes else []),
        *(["dd"] if writes else []),
    ]
    for name in programs:
        program = shutil.which(name, path="/usr/bin:/bin")
        assert program is not None, name
        (directory / name).symlink_to(program)
    stand_ins = {
        "app_process": 'printf \'[%s]\' "$CLASSPATH" "$@"; echo\n'
        f"cat > {shlex.quote(str(rest))}\n"
    }
    if not removes:
        stand_ins["rm"] = "exit 0\n"
    if chmod is not None:
        stand_ins["chmod"] = chmod
    if not writes:
        stand_ins["dd"] = "echo part; exit 1\n"
    for name, body in stand_ins.items():
        (directory / name).write_text(f"#!/bin/sh\n{body}", encoding="utf-8")
        (directory / name).chmod(0o755)
    assert clipboard.HELPER_COMMAND == COMMAND  # only the checked text runs
    assert COMMAND.count(JAR) == 3
    command = COMMAND.replace(JAR, shlex.quote(str(path)))
    command = command.replace(
        "/data/local/tmp/oat", shlex.quote(str(path.parent / "oat"))
    )
    assert "/data/local/tmp" not in command
    done = subprocess.run(
        shell.allow(command),
        env={"PATH": str(directory)},
        input=given,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,  # as in the raw ``exec:`` service
        check=False,
        timeout=30,
        umask=0o022,
    )
    return done.stdout.splitlines(), rest.read_bytes() if rest.exists() else None


@REAL_SHELL
@pytest.mark.parametrize("before", ["nothing", "a file", "a link", "a dangling link"])
def test_the_command_writes_a_new_file_that_only_its_owner_can_open(
    local_sh, tmp_path, before
):
    path = tmp_path / "clip.jar"
    target = tmp_path / "target"
    if before == "a file":
        path.write_bytes(b"old" * 2000)  # longer than the jar
        path.chmod(0o666)
    elif before != "nothing":
        path.symlink_to(target)
    if before == "a link":
        target.write_bytes(b"target")
        target.chmod(0o666)
    printed, rest = run_in_sh(local_sh, path)
    assert printed == [
        b"uiprobe-placed",
        f"[{path}][/][uiprobe.ClipHelper]".encode(),
    ]
    assert rest == TEXT.encode() + b"\nx"  # every byte after the jar
    assert not path.is_symlink()
    assert path.read_bytes() == PINNED
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    if before == "a link":
        assert target.read_bytes() == b"target"
        assert stat.S_IMODE(target.stat().st_mode) == 0o666
    else:
        assert not target.exists()


@REAL_SHELL
def test_the_command_removes_the_compiled_copies_of_an_earlier_run(local_sh, tmp_path):
    folder = tmp_path / "oat" / "x86_64"
    folder.mkdir(parents=True)
    names = ["uiprobe-clip.odex", "uiprobe-clip.vdex", "uiprobe-clip.art", "other.odex"]
    for name in names:
        (folder / name).write_bytes(b"old")
    printed, rest = run_in_sh(local_sh, tmp_path / "clip.jar")
    assert printed[0] == b"uiprobe-placed"
    assert rest == TEXT.encode() + b"\nx"
    assert [path.name for path in folder.iterdir()] == ["other.odex"]


@REAL_SHELL
@pytest.mark.parametrize("linked", ["oat", "oat/x86_64"])
def test_the_command_follows_no_linked_folder_and_starts_nothing(
    local_sh, tmp_path, linked
):
    target = tmp_path / "elsewhere"
    folder = target / "x86_64" if linked == "oat" else target
    folder.mkdir(parents=True)
    (folder / "uiprobe-clip.odex").write_bytes(b"theirs")
    link = tmp_path / linked
    link.parent.mkdir(exist_ok=True)
    link.symlink_to(target, target_is_directory=True)
    path = tmp_path / "clip.jar"
    printed, rest = run_in_sh(local_sh, path)
    assert printed == []
    assert rest is None
    assert not path.exists()
    assert (folder / "uiprobe-clip.odex").read_bytes() == b"theirs"


@REAL_SHELL
@pytest.mark.parametrize("closed_folder", ["oat", "oat/x86_64"])
@pytest.mark.parametrize("mode", [0o300, 0o600], ids=["not listed", "not searched"])
def test_the_command_starts_nothing_when_a_folder_cannot_be_looked_into(
    local_sh, tmp_path, closed_folder, mode
):
    copy = tmp_path / "oat" / "x86_64" / "uiprobe-clip.odex"
    copy.parent.mkdir(parents=True)
    copy.write_bytes(b"old")
    folder = tmp_path / closed_folder
    folder.chmod(mode)
    try:
        if os.access(folder, os.R_OK | os.X_OK):
            pytest.skip("this user can look into every folder")
        printed, rest = run_in_sh(local_sh, tmp_path / "clip.jar")
    finally:
        folder.chmod(0o700)
    assert b"uiprobe-placed" not in printed
    assert rest is None
    assert not (tmp_path / "clip.jar").exists()


@REAL_SHELL
def test_the_command_closes_the_folders_of_the_copies_to_others(local_sh, tmp_path):
    folder = tmp_path / "oat" / "x86_64"
    folder.mkdir(parents=True)
    (folder / "uiprobe-clip.odex").write_bytes(b"old")
    for each in (folder, folder.parent):
        each.chmod(0o777)
    printed, _ = run_in_sh(local_sh, tmp_path / "clip.jar")
    assert printed[0] == b"uiprobe-placed"
    assert list(folder.iterdir()) == []
    for each in (folder, folder.parent):
        assert stat.S_IMODE(each.stat().st_mode) == 0o755


@REAL_SHELL
def test_the_folder_oat_is_closed_before_it_is_listed(local_sh, tmp_path):
    # As if another program added a folder at the last moment: the stand-in for
    # ``chmod`` does so once, when it is called for ``oat``.
    oat = tmp_path / "oat"
    oat.mkdir()
    noted = tmp_path / "noted"
    late = oat / "late"
    run_in_sh(
        local_sh,
        tmp_path / "clip.jar",
        chmod=f'echo "$2" >> {shlex.quote(str(noted))}\n'
        f"[ -d {shlex.quote(str(late))} ] || /bin/mkdir {shlex.quote(str(late))}\n",
    )
    assert noted.read_text(encoding="utf-8").splitlines() == [str(oat), str(late)]


@REAL_SHELL
def test_the_command_starts_nothing_when_a_folder_cannot_be_closed(local_sh, tmp_path):
    folder = tmp_path / "oat" / "x86_64"
    folder.mkdir(parents=True)
    path = tmp_path / "clip.jar"
    printed, rest = run_in_sh(local_sh, path, chmod="exit 1\n")
    assert printed == []
    assert rest is None
    assert not path.exists()


@REAL_SHELL
def test_what_the_helper_makes_is_closed_to_others(local_sh, tmp_path):
    run_in_sh(local_sh, tmp_path / "clip.jar")
    # The stand-in for the helper wrote this file.
    assert stat.S_IMODE((tmp_path / "rest").stat().st_mode) == 0o600


@REAL_SHELL
def test_the_command_starts_nothing_when_a_compiled_copy_stays(local_sh, tmp_path):
    copy = tmp_path / "oat" / "x86_64" / "uiprobe-clip.odex"
    copy.parent.mkdir(parents=True)
    copy.write_bytes(b"old")
    printed, rest = run_in_sh(local_sh, tmp_path / "clip.jar", removes=False)
    assert printed == []
    assert rest is None
    assert not (tmp_path / "clip.jar").exists()


@REAL_SHELL
def test_the_command_starts_nothing_when_the_file_cannot_be_written(local_sh, tmp_path):
    path = tmp_path / "clip.jar"
    printed, rest = run_in_sh(local_sh, path, writes=False)
    assert printed == []
    assert rest is None
    assert path.read_bytes() == b"part\n"  # the clean-up removes it


@REAL_SHELL
def test_an_input_that_ends_early_is_no_failure_for_the_command(local_sh, tmp_path):
    # Nothing is left for the helper then. stateset sends the whole jar and keeps
    # the input open, so this needs a connection that broke.
    path = tmp_path / "clip.jar"
    printed, rest = run_in_sh(local_sh, path, given=PINNED[:-1])
    assert printed[0] == b"uiprobe-placed"
    assert rest == b""
    assert path.read_bytes() == PINNED[:-1]


@REAL_SHELL
def test_the_command_starts_nothing_when_a_folder_is_in_the_way(local_sh, tmp_path):
    path = tmp_path / "clip.jar"
    path.mkdir()
    printed, rest = run_in_sh(local_sh, path)
    assert b"uiprobe-placed" not in printed
    assert rest is None
    assert list(path.iterdir()) == []


@REAL_SHELL
@pytest.mark.parametrize("there", ["a file", "a link", "a dangling link"])
def test_the_command_writes_into_nothing_that_is_still_there(local_sh, tmp_path, there):
    # As if it came back right after the removal.
    path = tmp_path / "clip.jar"
    target = tmp_path / "target"
    if there == "a file":
        path.write_bytes(b"old")
    else:
        path.symlink_to(target)
    if there == "a link":
        target.write_bytes(b"old")
    printed, rest = run_in_sh(local_sh, path, removes=False)
    assert b"uiprobe-placed" not in printed
    assert rest is None
    if there == "a dangling link":
        assert not target.exists()
    else:
        assert path.read_bytes() == b"old"
