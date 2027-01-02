"""Tests for `Device.set_font_size` and ``stateset font-size``.

The commands are typed out here, and the tests check the whole ordered command
log the fake server received.
"""

from __future__ import annotations

import json
import math
import shlex
import struct
import time
from decimal import Decimal
from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest

from adbwire import state as device_state
from adbwire.errors import AdbError, DeviceNotFoundError, DeviceOfflineError
from adbwire.select import IDENTITY_COMMAND
from stateset import (
    MAX_FONT_SIZE,
    MIN_FONT_SIZE,
    Device,
    FontSizeChange,
    StateFailedError,
    cli,
)
from stateset.fontsize import _check_font_size, _parse_font_size
from tests.adbwire.fake_adb_server import Reset
from tests.fake_device import El, Screen, assert_no_resend_after_drop
from tests.font_size_device import READ, FontSizeAndroid, as_android_writes
from tests.pin_requests import violations

if TYPE_CHECKING:
    from collections.abc import Callable

    from tests.adbwire.fake_adb_server import FakeAdbServer

SERIAL = "emulator-5554"
TRANSPORT = 7
SCREENS = (Screen("main", "com.example.shop/.Main", (El((0, 0, 100, 100), text="A"),)),)

LOST = "connection to the adb server failed: "
MAY_HAVE = "; the font size may have changed: at first it was 1.0"
MAY_BE_BACK = "; the font size may or may not have been put back: at first it was 1.0"
NOT_PUT_BACK = "; the font size was not put back: at first it was 1.0"
DELETE = "settings delete system font_scale; echo uiprobe-exit:$?"


def put(text: str) -> str:
    return f"settings put system font_scale {text}; echo uiprobe-exit:$?"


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


def make(fake_adb: FakeAdbServer, font: str | None = "1.0") -> FontSizeAndroid:
    return FontSizeAndroid(
        fake_adb, SERIAL, SCREENS, start="main", transport_id=TRANSPORT, font=font
    )


def connect(fake_adb: FakeAdbServer) -> Device:
    return Device(adb_server=fake_adb.address)


def sent(fake_adb: FakeAdbServer) -> list[str]:
    """Every command the server received, in order."""
    assert {(serial, kind) for serial, kind, _ in fake_adb.commands} <= {
        (SERIAL, "shell")
    }
    assert fake_adb.unexpected == []
    return [command for _, _, command in fake_adb.commands]


def test_the_range_is_this() -> None:
    assert (MIN_FONT_SIZE, MAX_FONT_SIZE) == (0.25, 5.0)


# --- each value ---


@pytest.mark.parametrize(
    ("size", "text"),
    [(0.25, "0.25"), (0.85, "0.85"), (1.3, "1.3"), (2, "2.0"), (5, "5.0")],
)
@pytest.mark.parametrize("old", ["1.0", "1.15", "1.50"])
def test_each_size_is_set_and_put_back(fake_adb, waits, old, size, text):
    android = make(fake_adb, old)
    waits.during = android.settle
    with connect(fake_adb).set_font_size(size) as change:
        assert isinstance(change, FontSizeChange)
        assert (change.before, change.after) == (float(old), float(size))
        assert change.changed
        assert android.font == text
    assert android.font is not None
    assert float(android.font) == float(old)
    assert sent(fake_adb) == [READ, put(text), READ, READ, put(old), READ]
    assert waits == [1.0, 1.0]


def test_the_requests_word_for_word(fake_adb):
    make(fake_adb)
    connect(fake_adb).set_font_size(1.3)
    assert sent(fake_adb) == [
        "settings get system font_scale; echo uiprobe-exit:$?",
        "settings put system font_scale 1.3; echo uiprobe-exit:$?",
        "settings get system font_scale; echo uiprobe-exit:$?",
    ]


@pytest.mark.parametrize("settles", [False, True], ids=["reads-null", "reads-1.0"])
def test_a_setting_that_was_not_there_is_deleted_again(fake_adb, waits, settles):
    android = make(fake_adb, None)
    if settles:
        waits.during = android.settle
    with connect(fake_adb).set_font_size(1.3) as change:
        assert change.before == 1.0
    assert android.font == ("1.0" if settles else None)
    assert sent(fake_adb) == [READ, put("1.3"), READ, READ, DELETE, READ]


@pytest.mark.parametrize(
    ("old", "size"),
    [("1.0", 1), ("1", 1.0), (None, 1.0), ("1.30", 1.3), ("1.1234568", 1.123456789)],
)
def test_the_size_that_is_there_sends_no_change(fake_adb, waits, old, size):
    make(fake_adb, old)
    with connect(fake_adb).set_font_size(size) as change:
        assert (change.changed, change.before) == (False, change.after)
    assert sent(fake_adb) == [READ]
    assert waits == []


@pytest.mark.parametrize(
    "size", [1.123456789, 1 / 3, 0.1 + 0.2, 4.999999999999, 1 + 1 / 45, 10 / 39]
)
def test_a_size_with_many_digits_is_kept_as_android_rounds_it(fake_adb, waits, size):
    android = make(fake_adb)
    waits.during = android.settle
    with connect(fake_adb).set_font_size(size) as change:
        assert struct.pack("f", change.after) == struct.pack("f", size)
        assert android.font == str(change.after)
        assert len(android.font) <= 10
    assert android.font == "1.0"


def test_every_size_that_is_written_is_the_same_32_bit_float() -> None:
    for number in range(400):
        size = min(0.25 + number * 4.75 / 399 + 1e-9, 5.0) if number else 1 + 2**-24
        kept = _check_font_size(size)
        assert struct.pack("f", kept) == struct.pack("f", size)
        assert str(kept) == as_android_writes(str(Decimal(size)))


# Between 1.0 and the next 32-bit float stands 1.000000059604644775390625.
MIDPOINT = {
    "1.0000000596046447": "1.0",
    "1.000000059604644775390625": "1.0",
    "1.000000059604644775390626": "1.0000001",
    "1.0000000596046448": "1.0000001",
    # Between an odd one and the next: to the even one.
    "1.000000178813934326171875": "1.0000002",
    "4.999999761581420898437500": "5.0",
}


@pytest.mark.parametrize(("text", "kept"), MIDPOINT.items())
def test_a_decimal_is_rounded_once(capsys, fake_adb, text, kept):
    assert as_android_writes(text) == kept
    assert _parse_font_size(text) == float(kept)
    make(fake_adb, "1.3")
    assert invoke(capsys, fake_adb, "font-size", text)[0] == 0
    assert sent(fake_adb) == [READ, put(kept), READ]


def test_with_leaves_the_next_32_bit_float_that_somebody_wrote(fake_adb):
    android = make(fake_adb, "1.3")
    with (
        pytest.raises(StateFailedError) as info,
        connect(fake_adb).set_font_size(1.0),
    ):
        android.font = "1.0000000596046448"
    assert info.value.details["reason"] == "changed_meanwhile"
    assert info.value.details["after"] == 1.0000001


@pytest.mark.parametrize("size", [1.0000001, 0.9999999])
def test_the_next_32_bit_float_is_another_size(fake_adb, size):
    make(fake_adb, str(size))
    assert connect(fake_adb).set_font_size(1.0).changed


def test_the_wait_is_between_the_change_and_the_read(fake_adb, waits):
    make(fake_adb)
    seen: list[list[str]] = []
    waits.during = lambda: seen.append(sent(fake_adb))
    with connect(fake_adb).set_font_size(1.3):
        pass
    change = [READ, put("1.3")]
    assert seen == [change, [*change, READ, READ, put("1.0")]]


@pytest.mark.parametrize(
    ("value", "error"),
    [
        ("1.3", TypeError),
        (None, TypeError),
        (True, TypeError),
        (0.24, ValueError),
        (5.01, ValueError),
        (0, ValueError),
        (-1, ValueError),
        (10**400, ValueError),
        (math.nan, ValueError),
        (math.inf, ValueError),
    ],
)
def test_a_bad_argument_contacts_nothing(fake_adb, value, error):
    make(fake_adb)
    device = connect(fake_adb)
    before = list(fake_adb.requests)
    with pytest.raises(error):
        device.set_font_size(value)
    assert fake_adb.requests == before


# --- a reply that cannot be read ---

UNREADABLE = {
    "garbage": b"garbage\n",
    "empty": b"",
    "no-value": b"\nuiprobe-exit:0\n",
    "text": b"large\nuiprobe-exit:0\n",
    "nan": b"NaN\nuiprobe-exit:0\n",
    "exponent": b"1e0\nuiprobe-exit:0\n",
    "too-small": b"0.0\nuiprobe-exit:0\n",
    "too-large": b"5.1\nuiprobe-exit:0\n",
    "failed": b"1.0\nuiprobe-exit:1\n",
    "two-lines": b"1.0\n1.3\nuiprobe-exit:0\n",
    "cut": b"1.0\nuiprobe-exit:0",
    "33-characters": b"1." + b"0" * 31 + b"\nuiprobe-exit:0\n",
}


@pytest.mark.parametrize("name", UNREADABLE)
def test_an_unreadable_size_before_changes_nothing(fake_adb, name):
    android = make(fake_adb)
    android.read_replies[1] = UNREADABLE[name]
    with pytest.raises(StateFailedError) as info:
        connect(fake_adb).set_font_size(1.3)
    assert info.value.message == "the font size could not be read; nothing was changed"
    details = dict(info.value.details)
    assert bool(details.pop("output", "")) is bool(UNREADABLE[name])
    assert details == {"state": "font-size", "reason": "unreadable_before"}
    assert sent(fake_adb) == [READ]


@pytest.mark.parametrize("name", UNREADABLE)
def test_an_unreadable_size_after_says_what_was_before(fake_adb, name):
    android = make(fake_adb)
    android.read_replies[2] = UNREADABLE[name]
    with pytest.raises(StateFailedError) as info:
        connect(fake_adb).set_font_size(1.3)
    assert info.value.message == (
        "the change was sent, but the font size could not be read after it; at"
        " first it was 1.0"
    )
    assert info.value.details["reason"] == "unreadable_after"
    assert info.value.details["before"] == 1.0
    assert sent(fake_adb) == [READ, put("1.3"), READ]


# --- a change that did not work ---


@pytest.mark.parametrize("now", ["1.0", "2.0"], ids=["old", "third"])
def test_another_size_after_the_change_is_not_changed(fake_adb, now):
    android = make(fake_adb)
    android.read_replies[2] = f"{now}\nuiprobe-exit:0\n".encode()
    with pytest.raises(StateFailedError) as info:
        connect(fake_adb).set_font_size(1.3)
    assert info.value.message == (
        "the change was sent, but the font size is not the one asked for:"
        f" now {now}, at first it was 1.0"
    )
    assert info.value.details == {
        "state": "font-size",
        "reason": "not_changed",
        "before": 1.0,
        "before_settings": {"font_scale": 1.0},
        "after": float(now),
        "after_settings": {"font_scale": float(now)},
    }
    assert sent(fake_adb) == [READ, put("1.3"), READ]


def test_the_output_of_a_failed_change_is_in_the_details(fake_adb):
    android = make(fake_adb)
    android.write_ignored = True
    android.write_reply = b"Invalid value\nuiprobe-exit:255\n"
    with pytest.raises(StateFailedError) as info:
        connect(fake_adb).set_font_size(1.3)
    assert "Invalid value" in str(info.value.details["output"])


def test_the_setting_decides_when_the_change_reports_no_success(fake_adb):
    android = make(fake_adb)
    android.write_reply = b"uiprobe-exit:1\n"
    assert connect(fake_adb).set_font_size(1.3).changed


@pytest.mark.parametrize("fault", ["dropped", "read-lost", "offline"])
def test_an_error_after_the_change_says_it_may_have_changed(fake_adb, fault):
    android = make(fake_adb)

    def lose(kind: str) -> None:
        if kind == "write" and fault == "offline":
            fake_adb.devices[0]["state"] = "offline"

    android.drop_write = fault == "dropped"
    android.after_request = lose
    if fault == "read-lost":
        android.read_replies[2] = Reset()
    with pytest.raises(AdbError if fault != "offline" else DeviceOfflineError) as info:
        connect(fake_adb).set_font_size(1.3)
    assert info.value.message.endswith(MAY_HAVE)
    assert info.value.details["state"] == "font-size"
    assert info.value.details["before"] == 1.0
    assert info.value.details["may_have_changed"] is True
    expected = [READ, put("1.3")] + [READ] * (fault == "read-lost")
    assert sent(fake_adb) == expected
    assert_no_resend_after_drop(android, fake_adb)


@pytest.mark.parametrize("number", [1, 3], ids=["change", "putting-back"])
def test_a_change_that_was_not_sent(fake_adb, number):
    android = make(fake_adb)
    request = f"host:transport:{SERIAL}"

    def arm(kind: str) -> None:
        if kind == "read" and android.font_reads == number:
            fake_adb.reset(request)

    android.after_request = arm
    with pytest.raises(AdbError) as info, connect(fake_adb).set_font_size(1.3):
        pass
    assert "may_have_changed" not in info.value.details
    if number == 1:
        assert info.value.details == {"request": request}
        assert sent(fake_adb) == [READ]
    else:
        assert info.value.message.endswith(NOT_PUT_BACK)
        assert sent(fake_adb) == [READ, put("1.3"), READ, READ]


# --- with ---


def test_with_puts_back_when_the_block_raises(fake_adb):
    android = make(fake_adb)
    error = LookupError("from the block")
    with pytest.raises(LookupError) as info, connect(fake_adb).set_font_size(1.3):
        raise error
    assert info.value is error
    assert android.font == "1.0"
    assert not hasattr(error, "__notes__")


def test_with_leaves_a_size_that_was_changed_meanwhile(fake_adb):
    android = make(fake_adb)
    with (
        pytest.raises(StateFailedError) as info,
        connect(fake_adb).set_font_size(1.3),
    ):
        android.font = "2.0"
    assert info.value.message == (
        "the font size was changed meanwhile and is left as it is: now 2.0, at"
        " first it was 1.0"
    )
    assert info.value.details == {
        "state": "font-size",
        "reason": "changed_meanwhile",
        "before": 1.0,
        "before_settings": {"font_scale": 1.0},
        "after": 2.0,
        "after_settings": {"font_scale": 2.0},
    }
    assert sent(fake_adb) == [READ, put("1.3"), READ, READ]


def test_with_leaves_a_setting_that_was_deleted_meanwhile(fake_adb):
    android = make(fake_adb, "1.3")
    with (
        pytest.raises(StateFailedError) as info,
        connect(fake_adb).set_font_size(1.0),
    ):
        android.font = None
    assert info.value.message == (
        "the font size was changed meanwhile and is left as it is: now 1.0 (not"
        " set), at first it was 1.3"
    )
    assert info.value.details["reason"] == "changed_meanwhile"
    assert info.value.details["after_settings"] == {"font_scale": None}
    assert android.font is None


def test_a_setting_that_is_gone_after_the_change_is_not_changed(fake_adb):
    android = make(fake_adb, "1.3")
    android.read_replies[2] = b"null\nuiprobe-exit:0\n"
    with pytest.raises(StateFailedError) as info:
        connect(fake_adb).set_font_size(1.0)
    assert info.value.message == (
        "the change was sent, but the setting is not there: now 1.0 (not set), at"
        " first it was 1.3"
    )
    assert info.value.details["reason"] == "not_changed"


@pytest.mark.parametrize(
    ("answer", "back"),
    [
        (b"Deleted 1 rows\nuiprobe-exit:0\n", True),
        (b"Deleted 0 rows\nuiprobe-exit:0\n", False),
        (b"uiprobe-exit:0\n", False),
        (b"Deleted 1 rows\nuiprobe-exit:1\n", False),
    ],
)
def test_a_1_after_a_deletion_needs_the_word_of_the_device(
    fake_adb, waits, answer, back
):
    android = make(fake_adb, None)
    change = connect(fake_adb).set_font_size(1.3)
    android.write_reply = answer
    waits.during = android.settle
    if back:
        with change:
            pass
        return
    with pytest.raises(StateFailedError) as info, change:
        pass
    assert info.value.message == (
        "the change back was sent, but the deletion was not confirmed:"
        " now 1.0, at first it was 1.0 (not set)"
    )
    assert info.value.details["reason"] == "not_changed"
    assert info.value.details["before_settings"] == {"font_scale": None}


def test_errors_name_a_size_that_was_not_the_normal_one(fake_adb):
    android = make(fake_adb, "1.15")
    android.drop_write = True
    with pytest.raises(AdbError) as info:
        connect(fake_adb).set_font_size(1.3)
    assert info.value.message.endswith("at first it was 1.15")
    assert info.value.details["before"] == 1.15
    assert info.value.details["before_settings"] == {"font_scale": 1.15}


PUTTING_BACK = {
    "dropped": MAY_BE_BACK,
    "ignored": "the change back was sent, but the font size is not the one asked"
    " for: now 1.3, at first it was 1.0",
    "unreadable": NOT_PUT_BACK,
    "unreadable-after": "the change back was sent, but the font size could not be"
    " read after it; at first it was 1.0",
}


@pytest.mark.parametrize("raises", [False, True], ids=["alone", "block-raised"])
@pytest.mark.parametrize("fault", PUTTING_BACK)
def test_a_putting_back_that_fails(fake_adb, fault, raises):
    android = make(fake_adb)
    change = connect(fake_adb).set_font_size(1.3)
    android.drop_write = fault == "dropped"
    android.write_ignored = fault == "ignored"
    if fault.startswith("unreadable"):
        android.read_replies[3 if fault == "unreadable" else 4] = b"garbage\n"
    if raises:
        error = LookupError("from the block")
        with pytest.raises(LookupError) as info, change:
            raise error
        assert info.value is error
        [note] = error.__notes__
        assert note.startswith("putting the font size back failed: ")
    else:
        kind = AdbError if fault == "dropped" else StateFailedError
        with pytest.raises(kind) as failed, change:
            pass
        assert failed.value.details["before"] == 1.0
        note = failed.value.message
    assert note.endswith(PUTTING_BACK[fault])
    assert sent(fake_adb).count(put("1.0")) == (fault != "unreadable")
    assert_no_resend_after_drop(android, fake_adb)


def test_a_second_with_does_nothing(fake_adb):
    make(fake_adb)
    change = connect(fake_adb).set_font_size(1.3)
    with change:
        pass
    done = sent(fake_adb)
    assert len(done) == 6
    with change:
        pass
    assert sent(fake_adb) == done


# --- a pinned device ---


@pytest.mark.parametrize("other_device", [False, True], ids=["same", "other"])
def test_a_pinned_device_is_proven_again_after_an_unclear_change(
    fake_adb, other_device
):
    android = make(fake_adb)
    device = connect(fake_adb)
    device.pin_transport()
    android.write_reply = b"uiprobe-exit:1\n"

    def swap(kind: str) -> None:
        if kind == "write" and other_device:
            android.boot_id = "00000000-0000-0000-0000-000000000000"

    android.after_request = swap
    expected = [IDENTITY_COMMAND, READ, put("1.3"), IDENTITY_COMMAND]
    if other_device:
        with pytest.raises(DeviceNotFoundError) as info:
            device.set_font_size(1.3)
        assert info.value.message.endswith(MAY_HAVE)
    else:
        assert device.set_font_size(1.3).changed
        expected.append(READ)
    assert sent(fake_adb) == expected
    assert violations(fake_adb.requests, TRANSPORT) == []


@pytest.mark.parametrize("other_device", [False, True], ids=["same", "other"])
@pytest.mark.parametrize("answer", [b"", b"uiprobe-exit:0", b"uiprobe-exit:1\n"])
@pytest.mark.parametrize("old", ["1.0", None], ids=["put", "delete"])
def test_a_pinned_device_is_proven_again_after_an_unclear_putting_back(
    fake_adb, old, answer, other_device
):
    android = make(fake_adb, old)
    device = connect(fake_adb)
    device.pin_transport()
    change = device.set_font_size(1.3)
    android.write_reply = answer

    def swap(kind: str) -> None:
        if kind == "write" and other_device:
            android.boot_id = "00000000-0000-0000-0000-000000000000"

    android.after_request = swap
    back = DELETE if old is None else put("1.0")
    expected = [IDENTITY_COMMAND, READ, put("1.3"), READ, READ, back, IDENTITY_COMMAND]
    if other_device:
        with pytest.raises(DeviceNotFoundError) as info, change:
            pass
        assert info.value.details["may_have_changed"] is True
        assert "may or may not have been put back" in info.value.message
    else:
        with change:
            pass
        expected.append(READ)
    assert sent(fake_adb) == expected
    assert violations(fake_adb.requests, TRANSPORT) == []


# --- the command line ---


def invoke(capsys, fake_adb: FakeAdbServer, *argv: str) -> tuple[int, str, str]:
    code = cli.run(["--adb-server", fake_adb.address, *argv])
    captured = capsys.readouterr()
    return code, captured.out, captured.err


@pytest.mark.parametrize(
    ("old", "shown"), [("1.0", "1.0"), (None, "1.0"), ("1.1234568", "1.1234568")]
)
def test_cli_text_and_the_way_back_works(capsys, fake_adb, old, shown):
    android = make(fake_adb, old)
    code, out, err = invoke(capsys, fake_adb, "font-size", "1.30")
    assert (code, err) == (0, "")
    back = f"stateset -s {SERIAL} --adb-server {fake_adb.address} font-size {shown}"
    assert out == f"font-size: {shown} -> 1.3\nto put it back: {back}\n"
    code, out, err = invoke(capsys, fake_adb, "font-size", "1.3")
    assert (code, out, err) == (0, "font-size: 1.3 (no change)\n", "")
    # The printed command, run as it stands.
    assert cli.run(shlex.split(back)[1:]) == 0
    assert android.font == shown


def test_cli_json(capsys, fake_adb):
    make(fake_adb)
    for before, changed in ((1.0, True), (1.3, False)):
        code, out, err = invoke(capsys, fake_adb, "font-size", "1.3", "--json")
        assert (code, err) == (0, "")
        assert json.loads(out) == {
            "schema": "uiprobe.action/1",
            "action": "font-size",
            "before": before,
            "after": 1.3,
            "changed": changed,
            "device": {"serial": SERIAL},
        }


@pytest.mark.parametrize(
    "text",
    [
        *(
            "0.24",
            "5.1",
            "9",
            "0",
            "-1",
            "1e0",
            "nan",
            "1,3",
            "large",
            "",
            "+1",
        ),
        *(
            "1.",
            ".85",
            "0.24999999999999999",
            "5.0000000000000001",
            "1." + "0" * 31,
            "\uff11",
        ),
    ],
)
def test_cli_a_wrong_value_contacts_nothing(capsys, fake_adb, text):
    make(fake_adb)
    code, out, err = invoke(capsys, fake_adb, "font-size", text)
    assert (code, out) == (2, "")
    assert err == (
        "stateset: error: SIZE needs a plain decimal number from 0.25 to 5.0 (at"
        f" most 32 characters), not {text!r}\n"
    )
    assert fake_adb.requests == []


@pytest.mark.parametrize(
    ("text", "written"),
    [
        ("0001.25", "1.25"),
        ("1." + "3" + "0" * 29, "1.3"),
        ("0.250", "0.25"),
        ("5", "5.0"),
    ],
)
def test_cli_a_number_may_have_zeros_around_it(capsys, fake_adb, text, written):
    make(fake_adb)
    assert invoke(capsys, fake_adb, "font-size", text)[0] == 0
    assert sent(fake_adb)[1] == put(written)


def test_cli_a_failure_exits_with_18(capsys, fake_adb):
    android = make(fake_adb)
    android.write_ignored = True
    code, out, err = invoke(capsys, fake_adb, "font-size", "1.3")
    assert (code, out) == (18, "")
    assert err.startswith("stateset: error: the change was sent, but the font size")


def test_cli_the_help_names_the_range(capsys, monkeypatch):
    monkeypatch.setenv("COLUMNS", "200")
    assert cli.run(["font-size", "--help"]) == 0
    out = " ".join(capsys.readouterr().out.split())
    assert "a plain decimal number from 0.25 to 5.0, at most 32 characters, for" in out
    assert "for example 2 or 1.15; 1.0 is the normal size" in out
