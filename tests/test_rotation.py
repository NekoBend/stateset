"""Tests for `Device.set_rotation` and ``stateset rotation``.

The commands are typed out here, and every test checks the whole ordered
command log the fake server received.
"""

from __future__ import annotations

import dataclasses
import json
import re
import shlex
import sys
import time
from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest

from adbwire import adb
from adbwire import state as device_state
from adbwire.errors import (
    AdbError,
    AdbwireError,
    DeviceNotFoundError,
    DeviceOfflineError,
)
from adbwire.select import IDENTITY_COMMAND
from stateset import ROTATIONS, Device, RotationChange, StateFailedError, cli
from stateset.cli import commands
from tests.adbwire.conftest import split_windows_command_line
from tests.adbwire.fake_adb_server import Reset
from tests.fake_device import El, Screen, assert_no_resend_after_drop
from tests.pin_requests import violations
from tests.rotation_device import READ, RotationAndroid
from uiprobe._clishared import EXIT_CODES

if TYPE_CHECKING:
    from collections.abc import Callable

    from tests.adbwire.fake_adb_server import FakeAdbServer

SERIAL = "emulator-5554"
TRANSPORT = 7
SCREENS = (Screen("main", "com.example.shop/.Main", (El((0, 0, 100, 100), text="A"),)),)

END = "; echo uiprobe-exit:$?"
PUT_AUTO = "settings put system accelerometer_rotation "
PUT_FIXED = "settings put system user_rotation "
DELETE_AUTO = "settings delete system accelerometer_rotation"
DELETE_FIXED = "settings delete system user_rotation"

UPRIGHT = (320, 640)
SQUARE = (600, 600)
WIDE = (2560, 1600)
# The number of `user_rotation` that each word stands for.
NUMBERS = {
    UPRIGHT: {
        "portrait": 0,
        "landscape": 1,
        "reverse-portrait": 2,
        "reverse-landscape": 3,
    },
    WIDE: {
        "landscape": 0,
        "reverse-portrait": 1,
        "reverse-landscape": 2,
        "portrait": 3,
    },
}
NUMBERS[SQUARE] = NUMBERS[UPRIGHT]
WORDS = ("portrait", "landscape", "reverse-portrait", "reverse-landscape")


def described(word: str, auto: int | None, fixed: int | None) -> str:
    """The word and both settings, as the messages name them."""
    shown = ["null" if value is None else value for value in (auto, fixed)]
    return f"{word} (accelerometer_rotation {shown[0]}, user_rotation {shown[1]})"


def settings(auto: int | None, fixed: int | None) -> dict[str, int | None]:
    return {"accelerometer_rotation": auto, "user_rotation": fixed}


AT_FIRST = "at first it was " + described("auto", 1, 0)
# How the message of a connection that broke starts; the rest is the system's.
LOST = "connection to the adb server failed: "
MAY_HAVE = f"; the rotation may have changed: {AT_FIRST}"
MAY_BE_BACK = f"; the rotation may or may not have been put back: {AT_FIRST}"
NOT_PUT_BACK = f"; the rotation was not put back: {AT_FIRST}"
CHANGED_MEANWHILE = "the rotation was changed meanwhile and is left as it is: now "


def fixed_command(number: int) -> str:
    return f"{PUT_FIXED}{number} && {PUT_AUTO}0{END}"


AUTO_COMMAND = f"{PUT_AUTO}1{END}"
RESTORE = f"{PUT_AUTO}1 && {PUT_FIXED}0{END}"


def make(fake_adb: FakeAdbServer, **options: object) -> RotationAndroid:
    return RotationAndroid(
        fake_adb,
        SERIAL,
        SCREENS,
        start="main",
        transport_id=TRANSPORT,
        **options,  # ty: ignore[invalid-argument-type]
    )


def connect(fake_adb: FakeAdbServer) -> Device:
    return Device(adb_server=fake_adb.address)


class Waits(list[float]):
    """The waits that were asked for; `during` runs in each of them."""

    during: Callable[[], object] | None = None

    def sleep(self, seconds: float) -> None:
        self.append(seconds)
        if self.during is not None:
            self.during()


@pytest.fixture(autouse=True)
def waits(monkeypatch: pytest.MonkeyPatch) -> Waits:
    found = Waits()
    fake_time = SimpleNamespace(monotonic=time.monotonic, sleep=found.sleep)
    monkeypatch.setattr(device_state, "time", fake_time)
    return found


def sent(fake_adb: FakeAdbServer) -> list[str]:
    """Every command the server received, in order."""
    assert {(serial, kind) for serial, kind, _ in fake_adb.commands} <= {
        (SERIAL, "shell")
    }
    assert fake_adb.unexpected == []
    return [command for _, _, command in fake_adb.commands]


def test_the_values_are_these() -> None:
    assert (*WORDS, "auto") == ROTATIONS


# --- the wait for Android's own write ---


@pytest.mark.parametrize(
    ("rotation", "display", "expected"),
    [
        ("portrait", UPRIGHT, [1.0]),
        ("landscape", UPRIGHT, []),
        ("reverse-portrait", UPRIGHT, []),
        ("landscape", WIDE, [1.0]),
        ("portrait", WIDE, []),
    ],
)
def test_it_waits_after_the_number_zero(fake_adb, waits, rotation, display, expected):
    make(fake_adb, display=display)
    connect(fake_adb).set_rotation(rotation)
    assert waits == expected


def test_auto_does_not_wait(fake_adb, waits):
    make(fake_adb, auto=0, fixed=0)
    connect(fake_adb).set_rotation("auto")
    assert waits == []


@pytest.mark.parametrize(
    ("auto", "fixed", "expected"),
    [(1, 0, [1.0]), (1, None, [1.0]), (None, 2, [1.0]), (1, 2, [])],
)
def test_putting_back_waits_after_zero_and_a_deletion(
    fake_adb, waits, auto, fixed, expected
):
    make(fake_adb, auto=auto, fixed=fixed)
    with connect(fake_adb).set_rotation("landscape"):
        assert waits == []
    assert waits == expected


def test_the_wait_is_between_the_change_and_the_read(fake_adb, waits):
    make(fake_adb)
    waits.during = lambda: waits.append(len(sent(fake_adb)))
    connect(fake_adb).set_rotation("portrait")
    assert waits == [1.0, 2]
    assert sent(fake_adb) == [READ, fixed_command(0), READ]


def test_no_change_and_a_change_that_was_lost_do_not_wait(fake_adb, waits):
    android = make(fake_adb, auto=0, fixed=0)
    connect(fake_adb).set_rotation("portrait")
    android.fixed = 1
    android.drop_write = True
    with pytest.raises(AdbError):
        connect(fake_adb).set_rotation("portrait")
    assert waits == []


# --- each value ---


@pytest.mark.parametrize("display", [UPRIGHT, SQUARE, WIDE], ids=str)
@pytest.mark.parametrize("word", WORDS)
@pytest.mark.parametrize("start", ["auto", "fixed"])
def test_a_fixed_value_writes_its_number(fake_adb, display, word, start):
    number = NUMBERS[display][word]
    old = (1, 0) if start == "auto" else (0, (number + 1) % 4)
    android = make(fake_adb, display=display, auto=old[0], fixed=old[1])
    change = connect(fake_adb).set_rotation(word)
    assert (change.after, change.changed) == (word, True)
    names = {n: w for w, n in NUMBERS[display].items()}
    assert change.before == ("auto" if start == "auto" else names[old[1]])
    assert sent(fake_adb) == [READ, fixed_command(number), READ]
    assert (android.auto, android.fixed) == (0, number)


@pytest.mark.parametrize("display", [UPRIGHT, SQUARE, WIDE], ids=str)
@pytest.mark.parametrize("number", range(4))
def test_auto_writes_only_the_one_setting(fake_adb, display, number):
    android = make(fake_adb, display=display, auto=0, fixed=number)
    change = connect(fake_adb).set_rotation("auto")
    assert (change.after, change.changed) == ("auto", True)
    assert NUMBERS[display][change.before] == number
    assert sent(fake_adb) == [READ, AUTO_COMMAND, READ]
    assert (android.auto, android.fixed) == (1, number)


@pytest.mark.parametrize(
    ("physical", "override", "number"),
    [(UPRIGHT, (1280, 800), 3), (WIDE, (800, 1280), 0)],
    ids=["wide-override", "upright-override"],
)
def test_the_size_that_was_set_wins(fake_adb, physical, override, number):
    make(fake_adb, display=physical, override_size=override)
    connect(fake_adb).set_rotation("portrait")
    assert sent(fake_adb) == [READ, fixed_command(number), READ]


def test_the_requests_word_for_word(fake_adb):
    make(fake_adb)
    device = connect(fake_adb)
    device.set_rotation("reverse-portrait")
    device.set_rotation("auto")
    assert sent(fake_adb) == [
        "wm size; echo uiprobe-exit:$?;"
        " settings get system accelerometer_rotation; echo uiprobe-exit:$?;"
        " settings get system user_rotation; echo uiprobe-exit:$?;"
        " wm size; echo uiprobe-exit:$?",
        "settings put system user_rotation 2 && settings put system"
        " accelerometer_rotation 0; echo uiprobe-exit:$?",
        READ,
        READ,
        "settings put system accelerometer_rotation 1; echo uiprobe-exit:$?",
        READ,
    ]


@pytest.mark.parametrize(
    ("auto", "fixed", "display", "word"),
    [
        *((0, NUMBERS[UPRIGHT][word], UPRIGHT, word) for word in WORDS),
        (1, 2, UPRIGHT, "auto"),
        (None, None, UPRIGHT, "portrait"),
        (None, None, WIDE, "landscape"),
        (None, 1, UPRIGHT, "landscape"),
        (0, None, UPRIGHT, "portrait"),
    ],
)
def test_the_value_that_is_there_sends_no_write(fake_adb, auto, fixed, display, word):
    android = make(fake_adb, display=display, auto=auto, fixed=fixed)
    with connect(fake_adb).set_rotation(word) as change:
        assert (change.before, change.after, change.changed) == (word, word, False)
    assert sent(fake_adb) == [READ]
    assert (android.auto, android.fixed) == (auto, fixed)


@pytest.mark.parametrize(
    ("value", "error"),
    [
        (1, TypeError),
        (None, TypeError),
        (b"auto", TypeError),
        ("sideways", ValueError),
        ("", ValueError),
        ("Landscape", ValueError),
    ],
)
def test_a_bad_argument_contacts_nothing(fake_adb, value, error):
    make(fake_adb)
    device = connect(fake_adb)
    before = list(fake_adb.requests)
    with pytest.raises(error):
        device.set_rotation(value)
    assert fake_adb.requests == before
    assert sent(fake_adb) == []


# --- a reply that cannot be read ---


def reply(
    auto: str = "1",
    fixed: str = "0",
    size: str = "Physical size: 320x640",
    status: tuple[int, int, int] = (0, 0, 0),
    size_after: str | None = None,
) -> bytes:
    of_auto, of_fixed, of_size = status
    last = size if size_after is None else size_after
    parts = ((size, of_size), (auto, of_auto), (fixed, of_fixed), (last, of_size))
    return "".join(
        f"{text}\nuiprobe-exit:{code}\n" if text else f"uiprobe-exit:{code}\n"
        for text, code in parts
    ).encode()


UNREADABLE = {
    "garbage": b"garbage\n",
    "empty": b"",
    "other-null": reply(auto="NULL"),
    "error-text": reply(fixed="Error: null"),
    "empty-value": reply(auto=""),
    "auto-2": reply(auto="2"),
    "fixed-4": reply(fixed="4"),
    "fixed-minus": reply(fixed="-1"),
    "fixed-zeros": reply(fixed="00"),
    "auto-status": reply(status=(1, 0, 0)),
    "fixed-status": reply(status=(0, 1, 0)),
    "one-section-more": reply() + b"uiprobe-exit:0\n",
    "one-full-section-more": reply() + b"0\nuiprobe-exit:0\n",
    "cut-after-the-end": reply() + b"more",
    "size-status": reply(status=(0, 0, 255)),
    "cut": reply()[:-1],
    "cut-early": reply()[:20],
    "no-size": reply(size=""),
    "zero-width": reply(size="Physical size: 0x640"),
    "zero-height": reply(size="Physical size: 320x0"),
    "only-override": reply(size="Override size: 0x0"),
    "last-size-status": reply().removesuffix(b"0\n") + b"1\n",
    "two-sizes": reply(size="Physical size: 320x640\nPhysical size: 320x640"),
    "extra-line": reply(size="Physical size: 320x640\nmore"),
    "extra-value": reply(auto="1\n1"),
    "after-the-end": reply() + b"more\n",
}


@pytest.mark.parametrize("name", UNREADABLE)
def test_an_unreadable_value_before_changes_nothing(fake_adb, name):
    android = make(fake_adb)
    android.read_replies[1] = UNREADABLE[name]
    with pytest.raises(StateFailedError) as info:
        connect(fake_adb).set_rotation("landscape")
    assert info.value.message == "the rotation could not be read; nothing was changed"
    details = dict(info.value.details)
    output = details.pop("output", None)
    assert details == {"state": "rotation", "reason": "unreadable_before"}
    shown = UNREADABLE[name].decode().strip().replace("\n", "\\n")[:200]
    assert output == (shown or None)
    assert sent(fake_adb) == [READ]
    assert (android.auto, android.fixed) == (1, 0)


def test_a_size_that_was_set_is_enough(fake_adb):
    # Wide, so the number of landscape is 0.
    android = make(fake_adb)
    size = "Override size: 2560x1600"
    android.read_replies = {1: reply(size=size), 2: reply(auto="0", size=size)}
    change = connect(fake_adb).set_rotation("landscape")
    assert (change.before, change.after) == ("auto", "landscape")
    assert sent(fake_adb) == [READ, fixed_command(0), READ]


def test_replies_with_cr_lf_are_read(fake_adb):
    android = make(fake_adb, fixed=2)
    android.crlf = True
    with connect(fake_adb).set_rotation("landscape") as change:
        assert (change.before, change.after) == ("auto", "landscape")
    assert sent(fake_adb) == [
        READ,
        fixed_command(1),
        READ,
        READ,
        f"{PUT_AUTO}1 && {PUT_FIXED}2{END}",
        READ,
    ]
    assert (android.auto, android.fixed) == (1, 2)


# --- after the write ---


def test_an_unreadable_value_after_says_what_was_before(fake_adb):
    android = make(fake_adb)
    android.read_replies[2] = b"garbage\n"
    with pytest.raises(StateFailedError) as info:
        connect(fake_adb).set_rotation("landscape")
    assert info.value.message == (
        f"the change was sent, but the rotation could not be read after it; {AT_FIRST}"
    )
    assert info.value.details == {
        "state": "rotation",
        "reason": "unreadable_after",
        "before": "auto",
        "before_settings": {"accelerometer_rotation": 1, "user_rotation": 0},
        "output": "garbage",
    }
    assert sent(fake_adb) == [READ, fixed_command(1), READ]


def test_an_ignored_write_is_not_changed(fake_adb):
    android = make(fake_adb)
    android.write_ignored = True
    with pytest.raises(StateFailedError) as info:
        connect(fake_adb).set_rotation("landscape")
    assert info.value.message == (
        "the change was sent, but the rotation or its settings are not the"
        " ones asked for: now "
        f"{described('auto', 1, 0)}, {AT_FIRST}"
    )
    assert info.value.details == {
        "state": "rotation",
        "reason": "not_changed",
        "before": "auto",
        "before_settings": settings(1, 0),
        "after": "auto",
        "after_settings": settings(1, 0),
    }
    assert sent(fake_adb) == [READ, fixed_command(1), READ]


def test_a_write_of_which_only_the_first_part_worked(fake_adb):
    android = make(fake_adb)
    android.first_part_only = True
    with pytest.raises(StateFailedError) as info:
        connect(fake_adb).set_rotation("landscape")
    assert info.value.message == (
        "the change was sent, but the rotation or its settings are not the"
        " ones asked for: now "
        f"{described('auto', 1, 1)}, {AT_FIRST}"
    )
    assert info.value.details == {
        "state": "rotation",
        "reason": "not_changed",
        "before": "auto",
        "before_settings": {"accelerometer_rotation": 1, "user_rotation": 0},
        "after": "auto",
        "after_settings": {"accelerometer_rotation": 1, "user_rotation": 1},
        "output": "uiprobe-exit:1",
    }
    assert sent(fake_adb) == [READ, fixed_command(1), READ]


@pytest.mark.parametrize(
    "answer",
    [b"", b"uiprobe-exit:0", b"uiprobe-exit:1\n", b"garbage\n"],
    ids=["empty", "cut", "status", "garbage"],
)
def test_the_settings_decide_when_the_write_reports_no_success(fake_adb, answer):
    android = make(fake_adb)
    android.write_reply = answer
    change = connect(fake_adb).set_rotation("landscape")
    assert (change.after, change.changed) == ("landscape", True)
    assert sent(fake_adb) == [READ, fixed_command(1), READ]


def test_a_change_by_somebody_else_before_the_read_back_is_not_changed(fake_adb):
    android = make(fake_adb)

    def interfere(kind: str) -> None:
        if kind == "write":
            android.fixed = 3

    android.after_request = interfere
    with pytest.raises(StateFailedError) as info:
        connect(fake_adb).set_rotation("landscape")
    assert info.value.details["reason"] == "not_changed"
    assert info.value.details["after"] == "reverse-landscape"
    assert sent(fake_adb) == [READ, fixed_command(1), READ]


def assert_may_have_changed(error: AdbwireError, message: str) -> None:
    assert error.message.startswith(message)
    assert error.message.endswith(MAY_HAVE)
    details = dict(error.details)
    assert details.pop("request", details.pop("serial", None))
    details.pop("message", None)
    assert details == {
        "state": "rotation",
        "before": "auto",
        "before_settings": settings(1, 0),
        "may_have_changed": True,
    }


def test_a_dropped_write_is_not_sent_again(fake_adb):
    android = make(fake_adb)
    android.drop_write = True
    with pytest.raises(AdbError) as info:
        connect(fake_adb).set_rotation("landscape")
    assert_may_have_changed(info.value, LOST)
    assert sent(fake_adb) == [READ, fixed_command(1)]
    assert android.dropped == [fixed_command(1)]
    assert_no_resend_after_drop(android, fake_adb)
    assert (android.auto, android.fixed) == (0, 1)


def test_a_read_that_fails_after_the_write_says_it_may_have_changed(fake_adb):
    android = make(fake_adb)
    android.read_replies[2] = Reset()
    with pytest.raises(AdbError) as info:
        connect(fake_adb).set_rotation("landscape")
    assert_may_have_changed(info.value, LOST)
    assert sent(fake_adb) == [READ, fixed_command(1), READ]


@pytest.mark.parametrize(
    ("state", "error", "message"),
    [
        ("offline", DeviceOfflineError, "device 'emulator-5554' is offline"),
        (None, DeviceNotFoundError, "device 'emulator-5554' not found"),
    ],
    ids=["offline", "gone"],
)
def test_a_device_lost_before_the_read_back_may_have_changed(
    fake_adb, state, error, message
):
    android = make(fake_adb)

    def lose(kind: str) -> None:
        if kind != "write":
            return
        if state is None:
            fake_adb.devices.clear()
        else:
            fake_adb.devices[0]["state"] = state

    android.after_request = lose
    with pytest.raises(error) as info:
        connect(fake_adb).set_rotation("landscape")
    assert type(info.value) is error
    assert_may_have_changed(info.value, message + "; ")
    # The read back is refused with the selection of the device.
    assert sent(fake_adb) == [READ, fixed_command(1)]


# --- a failure before the write is written ---

# The request of the second exchange that is reset, and whether the device is
# pinned.
BEFORE_THE_WRITE = {
    "selection": (f"host:transport:{SERIAL}", False),
    "pinned-listing": ("host:devices-l", True),
    "pinned-selection": (f"host:transport-id:{TRANSPORT}", True),
}


def reset_after_read(
    fake_adb: FakeAdbServer, android: RotationAndroid, number: int, request: str
) -> None:
    """Reset every `request` that follows read `number` of the rotation."""

    def arm(kind: str) -> None:
        if kind == "read" and android.reads == number:
            fake_adb.reset(request)

    android.after_request = arm


@pytest.mark.parametrize("name", BEFORE_THE_WRITE)
def test_a_write_that_was_not_sent_changed_nothing(fake_adb, name):
    request, pinned = BEFORE_THE_WRITE[name]
    android = make(fake_adb)
    device = connect(fake_adb)
    if pinned:
        device.pin_transport()
    reset_after_read(fake_adb, android, 1, request)
    with pytest.raises(AdbError) as info:
        device.set_rotation("landscape")
    assert info.value.message.startswith(LOST)
    assert "rotation" not in info.value.message
    assert info.value.details == {"request": request}
    assert sent(fake_adb) == ([IDENTITY_COMMAND] if pinned else []) + [READ]
    assert fake_adb.requests[-1] == request
    assert (android.auto, android.fixed) == (1, 0)


@pytest.mark.parametrize("name", BEFORE_THE_WRITE)
def test_a_write_back_that_was_not_sent_says_not_put_back(fake_adb, name):
    request, pinned = BEFORE_THE_WRITE[name]
    android = make(fake_adb)
    device = connect(fake_adb)
    if pinned:
        device.pin_transport()
    reset_after_read(fake_adb, android, 3, request)
    with pytest.raises(AdbError) as info, device.set_rotation("landscape"):
        pass
    assert info.value.message.startswith(LOST)
    assert info.value.message.endswith(NOT_PUT_BACK)
    assert info.value.details == {
        "request": request,
        "state": "rotation",
        "before": "auto",
        "before_settings": settings(1, 0),
    }
    assert sent(fake_adb) == ([IDENTITY_COMMAND] if pinned else []) + [
        READ,
        fixed_command(1),
        READ,
        READ,
    ]
    assert (android.auto, android.fixed) == (0, 1)


def test_a_write_refused_at_the_last_check_changed_nothing(fake_adb, monkeypatch):
    # Something happens to the pin after the transport was selected and before
    # the write is written: the pin refuses the write there.
    android = make(fake_adb)
    device = connect(fake_adb)
    device.pin_transport()
    real = device._dispatch_guard

    def moved(epoch, dispatch):
        device._epoch += 1
        return real(epoch, dispatch)

    monkeypatch.setattr(device, "_dispatch_guard", moved)
    with pytest.raises(DeviceNotFoundError) as info:
        device.set_rotation("landscape")
    assert info.value.message == (
        f"{SERIAL} has to be proven again before an input (transport"
        f" {TRANSPORT}); nothing was sent"
    )
    assert info.value.details == {"serial": SERIAL, "reason": "pin_not_proven"}
    assert sent(fake_adb) == [IDENTITY_COMMAND, READ]
    assert fake_adb.requests[-1] == f"host:transport-id:{TRANSPORT}"
    assert (android.auto, android.fixed) == (1, 0)


def test_a_lost_reply_of_the_write_back_may_have_put_it_back(fake_adb):
    android = make(fake_adb)
    with pytest.raises(AdbError) as info, connect(fake_adb).set_rotation("landscape"):
        android.drop_write = True
    assert info.value.message.startswith(LOST)
    assert info.value.message.endswith(MAY_BE_BACK)
    assert info.value.details == {
        "request": f"shell:{RESTORE}",
        "state": "rotation",
        "before": "auto",
        "before_settings": settings(1, 0),
        "may_have_changed": True,
    }
    assert sent(fake_adb) == [READ, fixed_command(1), READ, READ, RESTORE]
    assert android.dropped == [RESTORE]
    assert_no_resend_after_drop(android, fake_adb)
    assert (android.auto, android.fixed) == (1, 0)


def test_a_read_that_fails_before_the_write_says_nothing_of_a_change(fake_adb):
    android = make(fake_adb)
    android.read_replies[1] = Reset()
    with pytest.raises(AdbError) as info:
        connect(fake_adb).set_rotation("landscape")
    assert "may_have_changed" not in info.value.details
    assert "may have changed" not in info.value.message
    assert sent(fake_adb) == [READ]


# --- with ---


@pytest.mark.parametrize(
    ("old", "word", "write", "restore"),
    [
        (
            (1, 2),
            "landscape",
            fixed_command(1),
            f"{PUT_AUTO}1 && {PUT_FIXED}2{END}",
        ),
        ((0, 3), "portrait", fixed_command(0), f"{PUT_FIXED}3 && {PUT_AUTO}0{END}"),
        (
            (None, None),
            "landscape",
            fixed_command(1),
            f"{DELETE_FIXED} && {DELETE_AUTO}{END}",
        ),
        (
            (None, None),
            "auto",
            AUTO_COMMAND,
            f"{DELETE_FIXED} && {DELETE_AUTO}{END}",
        ),
    ],
    ids=["auto", "fixed", "unset", "unset-to-auto"],
)
@pytest.mark.parametrize("zero", [False, True], ids=["reads-null", "reads-0"])
def test_with_puts_both_settings_back(fake_adb, old, word, write, restore, zero):
    android = make(fake_adb, auto=old[0], fixed=old[1])
    android.deleted_reads_zero = zero
    with connect(fake_adb).set_rotation(word) as change:
        assert isinstance(change, RotationChange)
        assert change.changed
        assert sent(fake_adb) == [READ, write, READ]
    assert sent(fake_adb) == [READ, write, READ, READ, restore, READ]
    assert (android.auto, android.fixed) == old


def test_with_puts_back_when_the_block_raises(fake_adb):
    android = make(fake_adb)
    error = LookupError("from the block")
    with pytest.raises(LookupError) as info, connect(fake_adb).set_rotation("portrait"):
        raise error
    assert info.value is error
    assert not getattr(error, "__notes__", [])
    assert sent(fake_adb)[-3:] == [READ, f"{PUT_AUTO}1 && {PUT_FIXED}0{END}", READ]
    assert len(sent(fake_adb)) == 6
    assert (android.auto, android.fixed) == (1, 0)


def test_with_leaves_a_rotation_that_was_changed_meanwhile(fake_adb):
    android = make(fake_adb)
    with (
        pytest.raises(StateFailedError) as info,
        connect(fake_adb).set_rotation("landscape"),
    ):
        android.fixed = 3
    assert info.value.message == (
        f"{CHANGED_MEANWHILE}{described('reverse-landscape', 0, 3)}, {AT_FIRST}"
    )
    assert info.value.details == {
        "state": "rotation",
        "reason": "changed_meanwhile",
        "before": "auto",
        "before_settings": {"accelerometer_rotation": 1, "user_rotation": 0},
        "after": "reverse-landscape",
        "after_settings": {"accelerometer_rotation": 0, "user_rotation": 3},
    }
    assert sent(fake_adb) == [READ, fixed_command(1), READ, READ]
    assert (android.auto, android.fixed) == (0, 3)


@pytest.mark.parametrize(
    ("folded", "now"),
    [((640, 320), "landscape"), ((300, 640), "portrait")],
    ids=["other-form", "other-size"],
)
def test_with_leaves_the_rotation_of_another_posture(fake_adb, folded, now):
    # Each posture of a foldable has its own settings. Here those of the folded
    # one are by chance the ones that the block had set in the other one.
    android = make(fake_adb, auto=0, fixed=3)
    with (
        pytest.raises(StateFailedError) as info,
        connect(fake_adb).set_rotation("portrait"),
    ):
        android.display = folded
    assert info.value.message == (
        "the display changed meanwhile, as when a device is folded or unfolded, and"
        f" the rotation is left as it is: now {described(now, 0, 0)},"
        f" at first it was {described('reverse-landscape', 0, 3)}"
    )
    assert info.value.details["reason"] == "changed_meanwhile"
    assert info.value.details["before"] == "reverse-landscape"
    assert info.value.details["after"] == now
    assert sent(fake_adb) == [READ, fixed_command(0), READ, READ]
    assert (android.auto, android.fixed) == (0, 0)


def test_with_puts_nothing_back_when_a_set_size_made_the_display_wide(fake_adb):
    android = make(fake_adb, auto=0, fixed=3)
    with (
        pytest.raises(StateFailedError, match="the display changed meanwhile"),
        connect(fake_adb).set_rotation("portrait"),
    ):
        android.override_size = (640, 320)
    assert (android.auto, android.fixed) == (0, 0)


def test_with_sees_another_posture_behind_a_size_that_was_set(fake_adb):
    android = make(fake_adb, auto=0, fixed=3, override_size=(200, 400))
    with (
        pytest.raises(StateFailedError, match="the display changed meanwhile"),
        connect(fake_adb).set_rotation("portrait"),
    ):
        android.display = (300, 640)
    assert (android.auto, android.fixed) == (0, 0)


FOLDED = "Physical size: 300x640"
MAY_BE_ANOTHER = (
    "the display changed meanwhile, as when a device is folded or unfolded, and"
    " another one may have been set"
)


@pytest.mark.parametrize("rotation", ["portrait", "landscape"])
def test_a_fold_during_the_first_read_changes_nothing(fake_adb, rotation):
    android = make(fake_adb, auto=0, fixed=0)
    android.read_replies[1] = reply(auto="0", size_after=FOLDED)
    with pytest.raises(StateFailedError) as info:
        connect(fake_adb).set_rotation(rotation)
    assert info.value.details["reason"] == "unreadable_before"
    assert sent(fake_adb) == [READ]


def test_a_fold_during_the_read_at_the_end_puts_nothing_back(fake_adb):
    android = make(fake_adb, auto=0, fixed=3)
    android.read_replies[3] = reply(auto="0", size_after=FOLDED)
    with (
        pytest.raises(
            StateFailedError, match="; the rotation was not put back"
        ) as info,
        connect(fake_adb).set_rotation("portrait"),
    ):
        pass
    assert info.value.details["reason"] == "unreadable_before"
    assert info.value.details["before"] == "reverse-landscape"
    assert sent(fake_adb) == [READ, fixed_command(0), READ, READ]


def test_a_fold_during_the_read_after_the_change_is_an_error(fake_adb):
    android = make(fake_adb, auto=0, fixed=3)
    android.read_replies[2] = reply(auto="0", size_after=FOLDED)
    with pytest.raises(StateFailedError) as info:
        connect(fake_adb).set_rotation("portrait")
    assert info.value.details["reason"] == "unreadable_after"


def test_a_fold_during_the_read_after_the_change_back_is_an_error(fake_adb):
    android = make(fake_adb, auto=0, fixed=3)
    android.read_replies[4] = reply(auto="0", fixed="3", size_after=FOLDED)
    with (
        pytest.raises(StateFailedError) as info,
        connect(fake_adb).set_rotation("portrait"),
    ):
        pass
    assert info.value.details["reason"] == "unreadable_after"


def test_a_size_that_was_set_tells_displays_apart_when_it_is_alone(fake_adb):
    android = make(fake_adb, auto=0, fixed=3)
    android.read_replies = {
        1: reply(auto="0", fixed="3", size="Override size: 200x400"),
        2: reply(auto="0", size="Override size: 200x400"),
        3: reply(auto="0", size="Override size: 240x480"),
    }
    with (
        pytest.raises(StateFailedError, match="the display changed meanwhile"),
        connect(fake_adb).set_rotation("portrait"),
    ):
        pass
    assert sent(fake_adb) == [READ, fixed_command(0), READ, READ]


def test_a_fold_before_the_change_is_an_error(fake_adb):
    # Both postures are upright, and the folded one takes the change.
    android = make(fake_adb, auto=0, fixed=3)
    android.read_replies[2] = reply(auto="0", size=FOLDED)
    with pytest.raises(StateFailedError) as info:
        connect(fake_adb).set_rotation("portrait")
    assert info.value.message == (
        f"the change was sent, but {MAY_BE_ANOTHER}: now {described('portrait', 0, 0)},"
        f" at first it was {described('reverse-landscape', 0, 3)}"
    )
    assert info.value.details["reason"] == "not_changed"


def test_a_fold_before_the_change_back_is_an_error(fake_adb):
    android = make(fake_adb, auto=0, fixed=3)
    android.read_replies[4] = reply(auto="0", fixed="3", size=FOLDED)
    with (
        pytest.raises(StateFailedError) as info,
        connect(fake_adb).set_rotation("portrait"),
    ):
        pass
    now = described("reverse-landscape", 0, 3)
    assert info.value.message == (
        f"the change back was sent, but {MAY_BE_ANOTHER}: now {now},"
        f" at first it was {now}"
    )
    assert info.value.details["reason"] == "not_changed"


def test_with_puts_back_when_only_a_size_of_the_same_form_was_set(fake_adb):
    android = make(fake_adb, auto=0, fixed=3)
    with connect(fake_adb).set_rotation("portrait"):
        android.override_size = (200, 400)
    assert (android.auto, android.fixed) == (0, 3)


NOTES = {
    "changed_meanwhile": (
        f"{CHANGED_MEANWHILE}{described('reverse-landscape', 0, 3)}, {AT_FIRST}"
    ),
    "dropped": MAY_BE_BACK,
    "ignored": (
        "the change back was sent, but the rotation or its settings are not the"
        " ones asked for:"
        f" now {described('landscape', 0, 1)}, {AT_FIRST}"
    ),
}


@pytest.mark.parametrize("fault", NOTES)
def test_the_error_of_the_block_goes_on_when_putting_back_fails(fake_adb, fault):
    android = make(fake_adb)
    error = LookupError("from the block")

    def block() -> None:
        if fault == "changed_meanwhile":
            android.fixed = 3
        elif fault == "dropped":
            android.drop_write = True
        else:
            android.write_ignored = True
        raise error

    change = connect(fake_adb).set_rotation("landscape")
    with pytest.raises(LookupError) as info, change:
        block()
    assert info.value is error
    [note] = error.__notes__
    text = note.removeprefix("putting the rotation back failed: ")
    assert text != note
    if fault == "dropped":
        assert text.startswith(LOST)
        assert text.endswith(NOTES[fault])
    else:
        assert text == NOTES[fault]
    expected = [READ, fixed_command(1), READ, READ]
    if fault != "changed_meanwhile":
        expected.append(RESTORE)
    if fault == "ignored":
        expected.append(READ)
    assert sent(fake_adb) == expected
    assert_no_resend_after_drop(android, fake_adb)


@pytest.mark.parametrize("answer", [b"garbage\n", Reset()], ids=["text", "reset"])
def test_an_unreadable_value_at_the_end_says_it_was_not_put_back(fake_adb, answer):
    android = make(fake_adb, fixed=2)
    android.read_replies[3] = answer
    error = StateFailedError if isinstance(answer, bytes) else AdbError
    with pytest.raises(error) as info, connect(fake_adb).set_rotation("landscape"):
        pass
    assert info.value.message.endswith(
        "; the rotation was not put back: at first it was auto"
        " (accelerometer_rotation 1, user_rotation 2)"
    )
    details = info.value.details
    assert (details["state"], details["before"]) == ("rotation", "auto")
    assert details["before_settings"] == {
        "accelerometer_rotation": 1,
        "user_rotation": 2,
    }
    assert sent(fake_adb) == [READ, fixed_command(1), READ, READ]
    assert (android.auto, android.fixed) == (0, 1)


def test_a_failed_putting_back_names_the_rotation_before_the_block(fake_adb):
    android = make(fake_adb)
    with (
        pytest.raises(StateFailedError) as info,
        connect(fake_adb).set_rotation("landscape"),
    ):
        android.write_ignored = True
    details = info.value.details
    assert details["reason"] == "not_changed"
    assert (details["before"], details["after"]) == ("auto", "landscape")


def test_a_second_with_does_nothing(fake_adb):
    make(fake_adb)
    change = connect(fake_adb).set_rotation("landscape")
    with change:
        pass
    done = sent(fake_adb)
    assert len(done) == 6
    with change:
        pass
    assert sent(fake_adb) == done


# --- what the putting back compares ---


def test_auto_with_a_number_written_meanwhile_is_set_but_not_put_back(fake_adb):
    android = make(fake_adb, auto=0, fixed=3)

    def interfere(kind: str) -> None:
        if kind == "write":
            android.fixed = 1

    android.after_request = interfere
    change = connect(fake_adb).set_rotation("auto")
    assert (change.before, change.after) == ("reverse-landscape", "auto")
    with pytest.raises(StateFailedError) as info, change:
        pass
    assert info.value.message == (
        f"{CHANGED_MEANWHILE}{described('auto', 1, 1)}, at first it was "
        + described("reverse-landscape", 0, 3)
    )
    assert info.value.details == {
        "state": "rotation",
        "reason": "changed_meanwhile",
        "before": "reverse-landscape",
        "before_settings": settings(0, 3),
        "after": "auto",
        "after_settings": settings(1, 1),
    }
    assert sent(fake_adb) == [READ, AUTO_COMMAND, READ, READ]
    assert (android.auto, android.fixed) == (1, 1)


@pytest.mark.parametrize(
    ("old", "word", "new", "shown"),
    [
        # The word stays; the number that was 0 is not set any more.
        ((1, 3), "portrait", (0, None), "portrait"),
        # Only accelerometer_rotation is another.
        ((1, 0), "landscape", (1, 1), "auto"),
        # Only user_rotation is another.
        ((1, 0), "landscape", (0, 2), "reverse-portrait"),
        # Only user_rotation is another, and the word stays auto.
        ((0, 3), "auto", (1, 1), "auto"),
    ],
    ids=["deleted", "auto-only", "number-only", "number-beside-auto"],
)
def test_a_setting_changed_in_the_block_is_left(fake_adb, old, word, new, shown):
    android = make(fake_adb, auto=old[0], fixed=old[1])
    with (
        pytest.raises(StateFailedError) as info,
        connect(fake_adb).set_rotation(word),
    ):
        android.auto, android.fixed = new
    first = "auto" if old[0] else WORDS[old[1]]
    assert info.value.message == (
        f"{CHANGED_MEANWHILE}{described(shown, *new)}, at first it was "
        + described(first, *old)
    )
    assert info.value.details == {
        "state": "rotation",
        "reason": "changed_meanwhile",
        "before": first,
        "before_settings": settings(*old),
        "after": shown,
        "after_settings": settings(*new),
    }
    write = AUTO_COMMAND if word == "auto" else fixed_command(NUMBERS[UPRIGHT][word])
    assert sent(fake_adb) == [READ, write, READ, READ]
    assert (android.auto, android.fixed) == new


@pytest.mark.parametrize(
    ("fixed", "word", "restore"),
    [
        (None, "landscape", f"{PUT_AUTO}1 && {DELETE_FIXED}{END}"),
        # The number left behind is 0, which a deleted one can read as.
        (None, "portrait", f"{PUT_AUTO}1 && {DELETE_FIXED}{END}"),
        (2, "landscape", f"{PUT_AUTO}1 && {PUT_FIXED}2{END}"),
    ],
    ids=["unset", "unset-left-at-0", "number"],
)
def test_a_write_back_of_which_only_the_first_part_ran(fake_adb, fixed, word, restore):
    android = make(fake_adb, fixed=fixed)
    number = NUMBERS[UPRIGHT][word]
    with (
        pytest.raises(StateFailedError) as info,
        connect(fake_adb).set_rotation(word),
    ):
        android.first_part_only = True
    assert info.value.message == (
        "the change back was sent, but the rotation or its settings are not the"
        " ones asked for: now "
        f"{described('auto', 1, number)}, at first it was "
        + described("auto", 1, fixed)
    )
    assert info.value.details == {
        "state": "rotation",
        "reason": "not_changed",
        "before": "auto",
        "before_settings": settings(1, fixed),
        "after": "auto",
        "after_settings": settings(1, number),
        "output": "uiprobe-exit:1",
    }
    assert sent(fake_adb) == [READ, fixed_command(number), READ, READ, restore, READ]


def test_a_display_that_became_wide_is_not_what_was_asked_for(fake_adb):
    android = make(fake_adb)
    android.read_replies[2] = reply(auto="0", fixed="1", size="Physical size: 640x320")
    with pytest.raises(StateFailedError) as info:
        connect(fake_adb).set_rotation("landscape")
    assert info.value.details["reason"] == "not_changed"
    assert info.value.details["after"] == "reverse-portrait"


@pytest.mark.parametrize("zero", [False, True], ids=["reads-null", "reads-0"])
def test_a_setting_that_was_never_there_needs_no_deletion(fake_adb, zero):
    # auto writes only accelerometer_rotation; the other is deleted in vain.
    android = make(fake_adb, auto=None, fixed=None)
    android.deleted_reads_zero = zero
    with connect(fake_adb).set_rotation("auto"):
        pass
    assert (android.auto, android.fixed) == (None, None)


@pytest.mark.parametrize(
    ("rows", "back"), [((0, 1), True), ((1, 0), False), ((0, 0), False)]
)
def test_the_deletion_of_the_very_setting_that_reads_0_counts(fake_adb, rows, back):
    # The number is deleted first. Only accelerometer_rotation reads 0 at the end.
    android = make(fake_adb, auto=None, fixed=None)
    change = connect(fake_adb).set_rotation("auto")
    android.deleted_reads_zero = True
    lines = [f"Deleted {count} rows\n" for count in rows]
    android.write_reply = ("".join(lines) + "uiprobe-exit:0\n").encode()
    if back:
        with change:
            pass
        return
    with pytest.raises(StateFailedError) as info, change:
        pass
    assert info.value.details["reason"] == "not_changed"
    assert info.value.details["after_settings"] == settings(0, None)


def test_a_block_in_a_block_that_deletes_is_not_put_back_twice(fake_adb):
    # The inner block deletes the number, which then reads 0 and not null.
    android = make(fake_adb, auto=0, fixed=None)
    android.deleted_reads_zero = True
    outer = connect(fake_adb).set_rotation("auto")
    with connect(fake_adb).set_rotation("landscape"):
        pass
    assert (android.auto, android.fixed) == (1, None)
    with pytest.raises(StateFailedError) as info, outer:
        pass
    assert info.value.details["reason"] == "changed_meanwhile"
    assert (android.auto, android.fixed) == (1, None)


def test_each_deletion_has_to_be_confirmed(fake_adb):
    android = make(fake_adb, auto=None, fixed=None)
    change = connect(fake_adb).set_rotation("landscape")
    android.deleted_reads_zero = True
    android.write_reply = b"Deleted 1 rows\nuiprobe-exit:0\n"
    with pytest.raises(StateFailedError) as info, change:
        pass
    assert info.value.details["reason"] == "not_changed"
    assert info.value.details["output"] == "Deleted 1 rows\\nuiprobe-exit:0"


@pytest.mark.parametrize(
    "answer", [b"Deleted 0 rows\nuiprobe-exit:0\n", b"uiprobe-exit:0\n"]
)
def test_a_0_without_a_deletion_is_not_put_back(fake_adb, answer):
    android = make(fake_adb, fixed=None)
    change = connect(fake_adb).set_rotation("portrait")
    android.first_part_only = True
    android.write_reply = answer
    with pytest.raises(StateFailedError) as info, change:
        pass
    assert info.value.details["reason"] == "not_changed"
    assert info.value.details["after_settings"] == settings(1, 0)
    assert (android.auto, android.fixed) == (1, 0)


def test_a_deleted_setting_that_reads_0_is_back_when_reported(fake_adb):
    android = make(fake_adb, fixed=None)
    android.deleted_reads_zero = True
    with connect(fake_adb).set_rotation("landscape"):
        pass
    restore = f"{PUT_AUTO}1 && {DELETE_FIXED}{END}"
    assert sent(fake_adb) == [READ, fixed_command(1), READ, READ, restore, READ]
    assert (android.auto, android.fixed) == (1, None)


# --- a reply of a write that is not a success, on a pinned device ---

BAD_ANSWERS = {"missing": b"", "cut": b"uiprobe-exit:0", "status": b"uiprobe-exit:1\n"}


def pinned(fake_adb: FakeAdbServer) -> Device:
    device = connect(fake_adb)
    device.pin_transport()
    return device


@pytest.mark.parametrize("other_device", [False, True], ids=["same", "other"])
@pytest.mark.parametrize("name", BAD_ANSWERS)
def test_a_pinned_device_is_proven_again_after_the_write(fake_adb, name, other_device):
    android = make(fake_adb)
    device = pinned(fake_adb)
    android.write_reply = BAD_ANSWERS[name]
    if other_device:

        def swap(kind: str) -> None:
            if kind == "write":
                android.boot_id = "00000000-0000-0000-0000-000000000000"

        android.after_request = swap
        with pytest.raises(DeviceNotFoundError) as info:
            device.set_rotation("landscape")
        assert info.value.message.endswith(MAY_HAVE)
        assert info.value.details["may_have_changed"] is True
    else:
        assert device.set_rotation("landscape").changed
    expected = [IDENTITY_COMMAND, READ, fixed_command(1), IDENTITY_COMMAND]
    assert sent(fake_adb) == expected + ([] if other_device else [READ])
    assert violations(fake_adb.requests, TRANSPORT) == []


@pytest.mark.parametrize("other_device", [False, True], ids=["same", "other"])
@pytest.mark.parametrize("name", BAD_ANSWERS)
def test_a_pinned_device_is_proven_again_after_the_write_back(
    fake_adb, name, other_device
):
    android = make(fake_adb)
    device = pinned(fake_adb)
    change = device.set_rotation("landscape")

    def swap(kind: str) -> None:
        if kind == "write" and other_device:
            android.boot_id = "00000000-0000-0000-0000-000000000000"

    android.after_request = swap
    android.write_reply = BAD_ANSWERS[name]
    if other_device:
        with pytest.raises(DeviceNotFoundError) as info, change:
            pass
        assert info.value.message.endswith(MAY_BE_BACK)
        assert info.value.details["may_have_changed"] is True
    else:
        with change:
            pass
    expected = [IDENTITY_COMMAND, READ, fixed_command(1), READ, READ, RESTORE]
    expected.append(IDENTITY_COMMAND)
    assert sent(fake_adb) == expected + ([] if other_device else [READ])
    assert violations(fake_adb.requests, TRANSPORT) == []


# --- exceptions that are not errors of the device ---


def watched(
    fake_adb: FakeAdbServer, raised: BaseException
) -> tuple[Device, RotationChange]:
    """A pinned device with the rotation set, whose pin watch raises `raised`.

    The watch is asked only when the device has to be proven again, so a read
    that fails has to come first (`lose_the_proof`).
    """
    android = make(fake_adb)
    device = pinned(fake_adb)
    android.override(re.compile(r"\Adumpsys "), Reset())

    def watch() -> bool:
        raise raised

    device.set_pin_watch(watch)
    return device, device.set_rotation("landscape")


def lose_the_proof(device: Device) -> None:
    with pytest.raises(AdbError):
        device.foreground()


def assert_nothing_written_back(fake_adb: FakeAdbServer) -> None:
    commands = [command for _, _, command in fake_adb.commands]
    assert commands[:4] == [IDENTITY_COMMAND, READ, fixed_command(1), READ]
    assert len(commands) == 5
    assert commands[4].startswith("dumpsys ")
    assert fake_adb.unexpected == []


def test_an_error_of_the_pin_watch_does_not_replace_that_of_the_block(fake_adb):
    device, change = watched(fake_adb, RuntimeError("from the watch"))
    error = LookupError("from the block")

    def block() -> None:
        lose_the_proof(device)
        raise error

    with pytest.raises(LookupError) as info, change:
        block()
    assert info.value is error
    assert error.__notes__ == ["putting the rotation back failed: from the watch"]
    assert_nothing_written_back(fake_adb)


def test_an_error_of_the_pin_watch_is_raised_as_it_is(fake_adb):
    raised = RuntimeError("from the watch")
    device, change = watched(fake_adb, raised)
    with pytest.raises(RuntimeError) as info, change:
        lose_the_proof(device)
    assert info.value is raised
    assert str(raised) == "from the watch"
    assert_nothing_written_back(fake_adb)


@dataclasses.dataclass(frozen=True)
class FrozenError(Exception):
    """An exception that refuses a note."""

    text: str


def test_an_error_of_the_block_that_takes_no_note_goes_on(fake_adb):
    android = make(fake_adb)
    error = FrozenError("from the block")

    def block() -> None:
        android.fixed = 3
        raise error

    change = connect(fake_adb).set_rotation("landscape")
    with pytest.raises(FrozenError) as info, change:
        block()
    assert info.value is error
    assert sent(fake_adb) == [READ, fixed_command(1), READ, READ]


def test_an_interrupt_while_putting_back_comes_first(fake_adb):
    raised = KeyboardInterrupt()
    device, change = watched(fake_adb, raised)
    error = LookupError("from the block")

    def block() -> None:
        lose_the_proof(device)
        raise error

    with pytest.raises(KeyboardInterrupt) as info, change:
        block()
    assert info.value is raised
    assert info.value.__context__ is error
    assert not getattr(error, "__notes__", [])
    assert_nothing_written_back(fake_adb)


def test_an_interrupt_in_the_block_survives_a_failed_putting_back(fake_adb):
    android = make(fake_adb)
    change = connect(fake_adb).set_rotation("landscape")
    interrupt = KeyboardInterrupt()

    def block() -> None:
        android.write_ignored = True
        raise interrupt

    with pytest.raises(KeyboardInterrupt) as info, change:
        block()
    assert info.value is interrupt
    assert interrupt.__notes__ == [
        f"putting the rotation back failed: {NOTES['ignored']}"
    ]
    assert sent(fake_adb) == [READ, fixed_command(1), READ, READ, RESTORE, READ]


# --- a pinned device ---


def test_a_pinned_device_keeps_the_rule_of_the_pin(fake_adb):
    android = make(fake_adb)
    device = connect(fake_adb)
    device.pin_transport()
    android.override(re.compile(r"\Adumpsys "), Reset())
    # The error is caught inside the block of the rotation.
    with device.set_rotation("landscape"), pytest.raises(AdbError):
        device.foreground()
    assert (android.auto, android.fixed) == (1, 0)
    assert violations(fake_adb.requests, TRANSPORT) == []
    assert fake_adb.unexpected == []
    commands = [command for _, _, command in fake_adb.commands]
    failed = next(c for c in commands if c.startswith("dumpsys "))
    assert commands == [
        IDENTITY_COMMAND,
        READ,
        fixed_command(1),
        READ,
        failed,
        # The read of the putting back proves the device again first.
        IDENTITY_COMMAND,
        READ,
        f"{PUT_AUTO}1 && {PUT_FIXED}0{END}",
        READ,
    ]


# --- the command line ---


def invoke(capsys, fake_adb: FakeAdbServer, *argv: str) -> tuple[int, str, str]:
    code = cli.run(["--adb-server", fake_adb.address, *argv])
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def way_back(*options: str) -> str:
    """The line that names the command which puts auto back."""
    words = ["stateset", "-s", SERIAL, *options, "rotation", "auto"]
    return f"to put it back: {' '.join(words)}\n"


def test_cli_text(capsys, fake_adb):
    # The device was not named, and the way back names it.
    make(fake_adb)
    code, out, err = invoke(capsys, fake_adb, "rotation", "landscape")
    assert (code, err) == (0, "")
    assert out == (
        "rotation: auto -> landscape\n"
        f"to put it back: stateset -s {SERIAL} --adb-server {fake_adb.address}"
        " rotation auto\n"
    )
    assert sent(fake_adb) == [READ, fixed_command(1), READ]
    code, out, err = invoke(capsys, fake_adb, "rotation", "landscape")
    assert (code, out, err) == (0, "rotation: landscape (no change)\n", "")
    assert sent(fake_adb) == [READ, fixed_command(1), READ, READ]


def test_cli_the_way_back_names_the_options_given_and_works(capsys, fake_adb, tmp_path):
    android = make(fake_adb)
    # It is never run: the server is there.
    folder = tmp_path / "my tools"
    folder.mkdir()
    windows = sys.platform == "win32"
    file = folder / ("adb.exe" if windows else "adb")
    file.write_text("", encoding="utf-8")
    file.chmod(0o755)
    program = str(file)
    argv = ("--no-start-server", "--adb", program, "-s", SERIAL)
    code, out, err = invoke(capsys, fake_adb, *argv, "rotation", "landscape")
    assert (code, err) == (0, "")
    # Without --adb: it chooses no device.
    line = way_back("--adb-server", fake_adb.address, "--no-start-server")
    assert out == "rotation: auto -> landscape\n" + line
    # The printed command, run as it stands.
    words = shlex.split(line.removeprefix("to put it back: "))
    assert cli.run(words[1:]) == 0
    # auto writes only accelerometer_rotation: the number stays.
    assert (android.auto, android.fixed) == (1, 1)
    assert sent(fake_adb) == [
        READ,
        fixed_command(1),
        READ,
        READ,
        AUTO_COMMAND,
        READ,
    ]


@pytest.mark.parametrize(
    "word",
    [
        SERIAL,
        "192.0.2.1:5555",
        "--serial=-x",
        "adb-R5CX (2)._adb-tls-connect._tcp",
        "a&b",
        "tcp:[fe80::1%eth0]:5037",
        "it's",
    ],
)
def test_a_printed_word_splits_alike_for_sh_and_windows(word):
    line = commands._quoted(word)
    assert shlex.split(line) == [word]
    assert split_windows_command_line(line) == [word]
    # Outside double quotes, cmd reads & as the end of the command.
    assert not set("&' \\") & set(re.sub(r'"[^"]*"', "", line))


@pytest.mark.parametrize("word", ["a$HOME", "a`b", 'a"b', "a!", "a\\"])
def test_a_printed_word_with_a_sign_of_sh_is_quoted_for_sh(word):
    line = commands._quoted(word)
    assert line.startswith("'")
    assert shlex.split(line) == [word]


def test_cli_the_way_back_of_a_serial_that_starts_with_a_hyphen(capsys, fake_adb):
    serial = "-test-device"
    RotationAndroid(fake_adb, serial, SCREENS, start="main")
    code, out, err = invoke(capsys, fake_adb, f"--serial={serial}", "rotation", "auto")
    assert (code, out, err) == (0, "rotation: auto (no change)\n", "")
    code, out, err = invoke(
        capsys, fake_adb, f"--serial={serial}", "rotation", "portrait"
    )
    assert (code, err) == (0, "")
    line = out.splitlines()[1].removeprefix("to put it back: ")
    assert line.startswith(f"stateset --serial={serial} --adb-server ")
    assert cli.run(shlex.split(line)[1:]) == 0


def test_cli_the_way_back_names_a_server_from_the_environment(
    capsys, fake_adb, monkeypatch
):
    android = make(fake_adb)
    with monkeypatch.context() as patch:
        patch.setenv("ANDROID_ADB_SERVER_PORT", str(fake_adb.port))
        assert cli.run(["--no-start-server", "rotation", "landscape"]) == 0
    line = capsys.readouterr().out.splitlines()[1].removeprefix("to put it back: ")
    assert f" --adb-server tcp:127.0.0.1:{fake_adb.port} " in line
    # Without the variable, the printed command still means the same server.
    assert cli.run(shlex.split(line)[1:]) == 0
    assert android.auto == 1


def test_cli_the_way_back_names_the_default_server_too(capsys, fake_adb, monkeypatch):
    android = make(fake_adb)
    server = adb.ServerAddress("127.0.0.1", fake_adb.port, is_default=True)
    monkeypatch.setattr(adb, "DEFAULT_SERVER", server)
    assert cli.run(["rotation", "landscape"]) == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    back = way_back("--adb-server", str(server))
    assert captured.out == "rotation: auto -> landscape\n" + back
    # A variable that is set later does not lead the command to another server.
    monkeypatch.setenv("ANDROID_ADB_SERVER_PORT", "1")
    words = shlex.split(back.removeprefix("to put it back: "))
    assert cli.run(words[1:]) == 0
    assert android.auto == 1
    assert sent(fake_adb)[:3] == [READ, fixed_command(1), READ]


def test_cli_json(capsys, fake_adb):
    make(fake_adb)
    for before, changed in (("auto", True), ("landscape", False)):
        argv = ("rotation", "landscape", "--json")
        code, out, err = invoke(capsys, fake_adb, *argv)
        assert (code, err) == (0, "")
        assert json.loads(out) == {
            "schema": "uiprobe.action/1",
            "action": "rotation",
            "before": before,
            "after": "landscape",
            "changed": changed,
            "device": {"serial": SERIAL},
        }
    assert sent(fake_adb) == [READ, fixed_command(1), READ, READ]


def test_cli_a_wrong_value_contacts_nothing(capsys, fake_adb):
    make(fake_adb)
    code, out, err = invoke(capsys, fake_adb, "rotation", "sideways")
    assert (code, out) == (2, "")
    assert err.startswith("stateset: error: ")
    assert fake_adb.requests == []


def test_cli_a_failure_has_the_number_of_state_failed(capsys, fake_adb):
    android = make(fake_adb)
    android.write_ignored = True
    code, out, err = invoke(capsys, fake_adb, "rotation", "landscape")
    assert out == ""
    assert err.startswith("stateset: error: the change was sent, but the rotation")
    assert sent(fake_adb) == [READ, fixed_command(1), READ]
    assert EXIT_CODES.get("state_failed") == 18
    assert code == 18


def test_cli_the_help_names_every_value(capsys, monkeypatch):
    # In a narrow terminal the help is broken at a hyphen too.
    monkeypatch.setenv("COLUMNS", "200")
    assert cli.run(["rotation", "--help"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("usage: stateset rotation ")
    words = set(re.findall(r"[a-z-]+", out))
    assert set(ROTATIONS) <= words
    text = " ".join(out.split())
    assert "the settings or the size cannot be read before the change" in text
    assert "the rotation or its settings are not the ones asked for after it" in text
