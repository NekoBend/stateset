"""Tests for `Device.set_dark_mode` and ``stateset dark-mode``.

The commands are typed out here, and the tests check the whole ordered command
log the fake server received.
"""

from __future__ import annotations

import json
import re
import shlex
from typing import TYPE_CHECKING

import pytest

from adbwire.errors import (
    AdbError,
    AdbwireError,
    DeviceNotFoundError,
    DeviceOfflineError,
)
from adbwire.select import IDENTITY_COMMAND
from stateset import DARK_MODES, DarkModeChange, Device, StateFailedError, cli
from tests.adbwire.fake_adb_server import Reset
from tests.dark_mode_device import READ, DarkModeAndroid
from tests.fake_device import El, Screen, assert_no_resend_after_drop
from tests.pin_requests import violations

if TYPE_CHECKING:
    from tests.adbwire.fake_adb_server import FakeAdbServer

SERIAL = "emulator-5554"
TRANSPORT = 7
SCREENS = (Screen("main", "com.example.shop/.Main", (El((0, 0, 100, 100), text="A"),)),)

# Android's word for each value, by API level.
ANDROID_10 = {"on": "yes", "off": "no", "auto": "auto"}
ANDROID_11 = {**ANDROID_10, "schedule": "custom"}
ANDROID_13 = {**ANDROID_10, "schedule": "custom_schedule", "bedtime": "custom_bedtime"}
WORDS = {
    29: ANDROID_10,
    30: ANDROID_11,
    32: ANDROID_11,
    33: ANDROID_13,
    37: ANDROID_13,
}
EVERY = [(level, word) for level, words in WORDS.items() for word in words]

LOST = "connection to the adb server failed: "
MAY_HAVE = "; the dark mode may have changed: at first it was off"
MAY_BE_BACK = "; the dark mode may or may not have been put back: at first it was off"
NOT_PUT_BACK = "; the dark mode was not put back: at first it was off"


def night(word: str) -> str:
    return f"cmd uimode night {word}; echo uiprobe-exit:$?"


ON, OFF = night("yes"), night("no")


def make(
    fake_adb: FakeAdbServer, *, level: int = 36, start: str = "no"
) -> DarkModeAndroid:
    return DarkModeAndroid(
        fake_adb,
        SERIAL,
        SCREENS,
        start="main",
        transport_id=TRANSPORT,
        level=level,
        night=start,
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


def reply(level: str = "36", mode: str = "Night mode: no", end: str = "0") -> bytes:
    return f"{level}\nuiprobe-exit:0\n{mode}\nuiprobe-exit:{end}\n".encode()


def test_the_values_are_these() -> None:
    assert DARK_MODES == ("on", "off", "auto", "schedule", "bedtime")


# --- each value ---


@pytest.mark.parametrize(("level", "word"), EVERY)
def test_each_value_is_set_and_put_back(fake_adb, level, word):
    words = WORDS[level]
    old = "off" if word != "off" else "on"
    android = make(fake_adb, level=level, start=words[old])
    with connect(fake_adb).set_dark_mode(word) as change:
        assert isinstance(change, DarkModeChange)
        assert (change.before, change.after, change.changed) == (old, word, True)
        assert android.night == words[word]
    assert android.night == words[old]
    expected = [READ, night(words[word]), READ, READ, night(words[old]), READ]
    assert sent(fake_adb) == expected


@pytest.mark.parametrize(("level", "word"), EVERY)
def test_each_value_is_read_and_put_back(fake_adb, level, word):
    words = WORDS[level]
    new = "on" if word != "on" else "off"
    android = make(fake_adb, level=level, start=words[word])
    with connect(fake_adb).set_dark_mode(new) as change:
        assert change.before == word
        assert repr(change) == (
            f"DarkModeChange(before={word!r}, after={new!r}, changed=True)"
        )
    assert android.night == words[word]


@pytest.mark.parametrize(("level", "word"), EVERY)
def test_the_value_that_is_there_sends_no_change(fake_adb, level, word):
    make(fake_adb, level=level, start=WORDS[level][word])
    with connect(fake_adb).set_dark_mode(word) as change:
        assert (change.before, change.after, change.changed) == (word, word, False)
    assert sent(fake_adb) == [READ]


def test_the_requests_word_for_word(fake_adb):
    make(fake_adb)
    connect(fake_adb).set_dark_mode("on")
    read = (
        "getprop ro.build.version.sdk; echo uiprobe-exit:$?;"
        " cmd uimode night; echo uiprobe-exit:$?"
    )
    assert sent(fake_adb) == [
        read,
        "cmd uimode night yes; echo uiprobe-exit:$?",
        read,
    ]


def test_replies_with_cr_lf_are_read(fake_adb):
    android = make(fake_adb)
    android.crlf = True
    assert connect(fake_adb).set_dark_mode("on").changed


@pytest.mark.parametrize(
    ("value", "error"),
    [
        (True, TypeError),
        (None, TypeError),
        (b"on", TypeError),
        ("yes", ValueError),
        ("", ValueError),
        ("On", ValueError),
        ("on; reboot", ValueError),
    ],
)
def test_a_bad_argument_contacts_nothing(fake_adb, value, error):
    make(fake_adb)
    device = connect(fake_adb)
    before = list(fake_adb.requests)
    with pytest.raises(error):
        device.set_dark_mode(value)
    assert fake_adb.requests == before


# --- an Android that does not have it ---


@pytest.mark.parametrize("answer", ["", "Night mode: no", "No shell command."])
@pytest.mark.parametrize("end", ["0", "255"])
@pytest.mark.parametrize("word", DARK_MODES)
@pytest.mark.parametrize("level", [24, 28])
def test_an_old_android_is_refused(fake_adb, level, word, end, answer):
    android = make(fake_adb)
    android.read_replies[1] = reply(str(level), answer, end)
    with pytest.raises(StateFailedError) as info:
        connect(fake_adb).set_dark_mode(word)
    assert info.value.message == (
        "the dark mode needs Android 10 (API 29) or newer, and this device has"
        f" API {level}; nothing was changed"
    )
    assert info.value.details == {
        "state": "dark-mode",
        "reason": "unsupported",
        "api_level": level,
    }
    assert sent(fake_adb) == [READ]


@pytest.mark.parametrize(
    ("level", "word", "needs"),
    [
        (29, "schedule", "Android 11 (API 30)"),
        (29, "bedtime", "Android 13 (API 33)"),
        (32, "bedtime", "Android 13 (API 33)"),
    ],
)
def test_a_value_that_this_android_does_not_have(fake_adb, level, word, needs):
    make(fake_adb, level=level)
    with pytest.raises(StateFailedError) as info:
        connect(fake_adb).set_dark_mode(word)
    assert info.value.message == (
        f"the dark mode {word} needs {needs} or newer, and this device has API"
        f" {level}; nothing was changed"
    )
    assert info.value.details["reason"] == "unsupported"
    assert sent(fake_adb) == [READ]


# --- a reply that cannot be read ---

UNREADABLE = {
    "garbage": b"garbage\n",
    "empty": b"",
    "unknown": reply(mode="Night mode: unknown"),
    "android-11-word-on-16": reply(mode="Night mode: custom"),
    "android-13-word-on-11": reply("30", "Night mode: custom_schedule"),
    "no-service": reply(mode="cmd: Can't find service: uimode", end="20"),
    "failed": reply(end="1"),
    "level-empty": reply(""),
    "level-text": reply("x"),
    "level-zero": reply("036"),
    "two-lines": reply(mode="Night mode: no\nNight mode: yes"),
    "cut": reply()[:-1],
    "cut-after-the-level": b"36\nuiprobe-exit:0\n",
}


@pytest.mark.parametrize("name", UNREADABLE)
def test_an_unreadable_value_before_changes_nothing(fake_adb, name):
    android = make(fake_adb)
    android.read_replies[1] = UNREADABLE[name]
    with pytest.raises(StateFailedError) as info:
        connect(fake_adb).set_dark_mode("on")
    assert info.value.message == "the dark mode could not be read; nothing was changed"
    details = dict(info.value.details)
    assert bool(details.pop("output", "")) is bool(UNREADABLE[name])
    assert details == {"state": "dark-mode", "reason": "unreadable_before"}
    assert sent(fake_adb) == [READ]


@pytest.mark.parametrize("name", UNREADABLE)
def test_an_unreadable_value_after_says_what_was_before(fake_adb, name):
    android = make(fake_adb)
    android.read_replies[2] = UNREADABLE[name]
    with pytest.raises(StateFailedError) as info:
        connect(fake_adb).set_dark_mode("on")
    assert info.value.message == (
        "the change was sent, but the dark mode could not be read after it; at"
        " first it was off"
    )
    assert info.value.details["reason"] == "unreadable_after"
    assert info.value.details["before"] == "off"
    assert sent(fake_adb) == [READ, ON, READ]


def test_a_third_value_after_the_change_is_not_changed(fake_adb):
    android = make(fake_adb)
    android.read_replies[2] = reply(mode="Night mode: auto")
    with pytest.raises(StateFailedError) as info:
        connect(fake_adb).set_dark_mode("on")
    assert info.value.details == {
        "state": "dark-mode",
        "reason": "not_changed",
        "before": "off",
        "after": "auto",
    }
    assert sent(fake_adb) == [READ, ON, READ]


def test_another_api_level_after_the_change_is_an_error(fake_adb):
    android = make(fake_adb)
    android.read_replies[2] = reply("32", "Night mode: yes")
    with pytest.raises(StateFailedError) as info:
        connect(fake_adb).set_dark_mode("on")
    assert info.value.message == (
        "the change was sent, but another device answers under this serial: its API"
        " level is 32 and its dark mode on, at first they were 36 and off"
    )
    assert info.value.details == {
        "state": "dark-mode",
        "reason": "not_changed",
        "before": "off",
        "after": "on",
        "before_api_level": 36,
        "after_api_level": 32,
    }
    assert sent(fake_adb) == [READ, ON, READ]


def test_an_old_level_after_the_change_is_unreadable(fake_adb):
    android = make(fake_adb)
    android.read_replies[2] = reply("28")
    with pytest.raises(StateFailedError) as info:
        connect(fake_adb).set_dark_mode("on")
    assert info.value.details["reason"] == "unreadable_after"


# --- a change that did not work ---


def test_a_refused_change_is_not_changed(fake_adb):
    # Android prints the value that still holds, and ends with 0.
    android = make(fake_adb)
    android.write_ignored = True
    with pytest.raises(StateFailedError) as info:
        connect(fake_adb).set_dark_mode("on")
    assert info.value.message == (
        "the change was sent, but the dark mode is not the one asked for: now off,"
        " at first it was off"
    )
    assert info.value.details == {
        "state": "dark-mode",
        "reason": "not_changed",
        "before": "off",
        "after": "off",
    }
    assert sent(fake_adb) == [READ, ON, READ]


def test_the_output_of_a_failed_change_is_in_the_details(fake_adb):
    android = make(fake_adb)
    android.write_ignored = True
    android.write_reply = b"Error: no\nuiprobe-exit:255\n"
    with pytest.raises(StateFailedError) as info:
        connect(fake_adb).set_dark_mode("on")
    assert "Error: no" in str(info.value.details["output"])


def test_the_value_decides_when_the_change_reports_no_success(fake_adb):
    android = make(fake_adb)
    android.write_reply = b"uiprobe-exit:1\n"
    assert connect(fake_adb).set_dark_mode("on").changed


def assert_may_have_changed(error: AdbwireError, message: str) -> None:
    assert error.message.startswith(message)
    assert error.message.endswith(MAY_HAVE)
    assert error.details["state"] == "dark-mode"
    assert error.details["before"] == "off"
    assert error.details["may_have_changed"] is True


def test_a_dropped_change_is_not_sent_again(fake_adb):
    android = make(fake_adb)
    android.drop_write = True
    with pytest.raises(AdbError) as info:
        connect(fake_adb).set_dark_mode("on")
    assert_may_have_changed(info.value, LOST)
    assert sent(fake_adb) == [READ, ON]
    assert_no_resend_after_drop(android, fake_adb)


def test_a_read_that_fails_after_the_change_says_it_may_have_changed(fake_adb):
    android = make(fake_adb)
    android.read_replies[2] = Reset()
    with pytest.raises(AdbError) as info:
        connect(fake_adb).set_dark_mode("on")
    assert_may_have_changed(info.value, LOST)


def test_a_device_lost_before_the_read_back_may_have_changed(fake_adb):
    android = make(fake_adb)

    def lose(kind: str) -> None:
        if kind == "write":
            fake_adb.devices[0]["state"] = "offline"

    android.after_request = lose
    with pytest.raises(DeviceOfflineError) as info:
        connect(fake_adb).set_dark_mode("on")
    assert_may_have_changed(info.value, "device 'emulator-5554' is offline; ")


@pytest.mark.parametrize("number", [1, 3], ids=["change", "putting-back"])
def test_a_change_that_was_not_sent(fake_adb, number):
    android = make(fake_adb)
    request = f"host:transport:{SERIAL}"

    def arm(kind: str) -> None:
        if kind == "read" and android.night_reads == number:
            fake_adb.reset(request)

    android.after_request = arm
    with pytest.raises(AdbError) as info, connect(fake_adb).set_dark_mode("on"):
        pass
    assert "may_have_changed" not in info.value.details
    if number == 1:
        assert info.value.details == {"request": request}
        assert "dark mode" not in info.value.message
        assert sent(fake_adb) == [READ]
    else:
        assert info.value.message.endswith(NOT_PUT_BACK)
        assert sent(fake_adb) == [READ, ON, READ, READ]


# --- with ---


def test_with_puts_back_when_the_block_raises(fake_adb):
    android = make(fake_adb)
    error = LookupError("from the block")
    with pytest.raises(LookupError) as info, connect(fake_adb).set_dark_mode("on"):
        raise error
    assert info.value is error
    assert android.night == "no"
    assert not hasattr(error, "__notes__")


def test_with_leaves_a_value_that_was_changed_meanwhile(fake_adb):
    android = make(fake_adb)
    with (
        pytest.raises(StateFailedError) as info,
        connect(fake_adb).set_dark_mode("on"),
    ):
        android.night = "auto"
    assert info.value.message == (
        "the dark mode was changed meanwhile and is left as it is: now auto, at"
        " first it was off"
    )
    assert info.value.details == {
        "state": "dark-mode",
        "reason": "changed_meanwhile",
        "before": "off",
        "after": "auto",
    }
    assert sent(fake_adb) == [READ, ON, READ, READ]


@pytest.mark.parametrize("start", ["no", "custom_bedtime"])
def test_with_sends_nothing_to_a_device_of_another_api_level(fake_adb, start):
    android = make(fake_adb, start=start)
    with (
        pytest.raises(StateFailedError) as info,
        connect(fake_adb).set_dark_mode("on") as change,
    ):
        android.level = 32
    assert info.value.message == (
        "the dark mode was not put back: another device answers under this serial:"
        " its API level is 32 and its dark mode on, at first they were 36 and"
        f" {change.before}"
    )
    assert info.value.details == {
        "state": "dark-mode",
        "reason": "changed_meanwhile",
        "before": change.before,
        "after": "on",
        "before_api_level": 36,
        "after_api_level": 32,
    }
    assert sent(fake_adb) == [READ, ON, READ, READ]


def test_another_api_level_after_the_putting_back_is_an_error(fake_adb):
    android = make(fake_adb)
    android.read_replies[4] = reply("32")
    with pytest.raises(StateFailedError) as info, connect(fake_adb).set_dark_mode("on"):
        pass
    assert info.value.message == (
        "the change back was sent, but another device answers under this serial: its"
        " API level is 32 and its dark mode off, at first they were 36 and off"
    )
    assert info.value.details["reason"] == "not_changed"
    assert info.value.details["after_api_level"] == 32
    assert sent(fake_adb) == [READ, ON, READ, READ, OFF, READ]


@pytest.mark.parametrize("answer", [b"garbage\n", Reset()], ids=["text", "reset"])
def test_a_read_that_fails_after_the_putting_back(fake_adb, answer):
    android = make(fake_adb)
    android.read_replies[4] = answer
    error = StateFailedError if isinstance(answer, bytes) else AdbError
    with pytest.raises(error) as info, connect(fake_adb).set_dark_mode("on"):
        pass
    details = info.value.details
    assert details["before"] == "off"
    if isinstance(answer, bytes):
        assert details["reason"] == "unreadable_after"
        assert info.value.message == (
            "the change back was sent, but the dark mode could not be read after it;"
            " at first it was off"
        )
    else:
        assert details["may_have_changed"] is True
        assert info.value.message.endswith(MAY_BE_BACK)
    assert sent(fake_adb) == [READ, ON, READ, READ, OFF, READ]


@pytest.mark.parametrize("fault", ["dropped", "ignored", "unreadable"])
def test_the_error_of_the_block_goes_on_when_putting_back_fails(fake_adb, fault):
    android = make(fake_adb)
    error = LookupError("from the block")
    change = connect(fake_adb).set_dark_mode("on")
    android.drop_write = fault == "dropped"
    android.write_ignored = fault == "ignored"
    if fault == "unreadable":
        android.read_replies[3] = b"garbage\n"
    with pytest.raises(LookupError) as info, change:
        raise error
    assert info.value is error
    [note] = error.__notes__
    assert note.startswith("putting the dark mode back failed: ")
    assert note.endswith(
        {
            "dropped": MAY_BE_BACK,
            "ignored": "the change back was sent, but the dark mode is not the one"
            " asked for: now on, at first it was off",
            "unreadable": NOT_PUT_BACK,
        }[fault]
    )
    assert_no_resend_after_drop(android, fake_adb)


def test_a_second_with_does_nothing(fake_adb):
    make(fake_adb)
    change = connect(fake_adb).set_dark_mode("on")
    with change:
        pass
    done = sent(fake_adb)
    assert done == [READ, ON, READ, READ, OFF, READ]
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
    expected = [IDENTITY_COMMAND, READ, ON, IDENTITY_COMMAND]
    if other_device:
        with pytest.raises(DeviceNotFoundError) as info:
            device.set_dark_mode("on")
        assert info.value.message.endswith(MAY_HAVE)
    else:
        assert device.set_dark_mode("on").changed
        expected.append(READ)
    assert sent(fake_adb) == expected
    assert violations(fake_adb.requests, TRANSPORT) == []


# --- the command line ---


def invoke(capsys, fake_adb: FakeAdbServer, *argv: str) -> tuple[int, str, str]:
    code = cli.run(["--adb-server", fake_adb.address, *argv])
    captured = capsys.readouterr()
    return code, captured.out, captured.err


@pytest.mark.parametrize(
    ("start", "word"), [("no", "off"), ("custom_bedtime", "bedtime")]
)
def test_cli_text_and_the_way_back_works(capsys, fake_adb, start, word):
    android = make(fake_adb, start=start)
    code, out, err = invoke(capsys, fake_adb, "dark-mode", "on")
    assert (code, err) == (0, "")
    back = f"stateset -s {SERIAL} --adb-server {fake_adb.address} dark-mode {word}"
    assert out == f"dark-mode: {word} -> on\nto put it back: {back}\n"
    code, out, err = invoke(capsys, fake_adb, "dark-mode", "on")
    assert (code, out, err) == (0, "dark-mode: on (no change)\n", "")
    # The printed command, run as it stands.
    assert cli.run(shlex.split(back)[1:]) == 0
    assert android.night == start


def test_cli_json(capsys, fake_adb):
    make(fake_adb)
    for before, changed in (("off", True), ("on", False)):
        code, out, err = invoke(capsys, fake_adb, "dark-mode", "on", "--json")
        assert (code, err) == (0, "")
        assert json.loads(out) == {
            "schema": "uiprobe.action/1",
            "action": "dark-mode",
            "before": before,
            "after": "on",
            "changed": changed,
            "device": {"serial": SERIAL},
        }


def test_cli_a_wrong_value_contacts_nothing(capsys, fake_adb):
    make(fake_adb)
    code, out, err = invoke(capsys, fake_adb, "dark-mode", "yes")
    assert (code, out) == (2, "")
    assert err.startswith("stateset: error: ")
    assert fake_adb.requests == []


def test_cli_an_old_android_exits_with_18(capsys, fake_adb):
    make(fake_adb, level=28)
    code, out, err = invoke(capsys, fake_adb, "dark-mode", "on")
    assert (code, out) == (18, "")
    assert err.startswith(
        "stateset: error: the dark mode needs Android 10 (API 29) or newer"
    )


def test_cli_json_of_a_failure(capsys, fake_adb):
    make(fake_adb, level=28)
    code, out, err = invoke(capsys, fake_adb, "dark-mode", "on", "--json")
    assert (code, err) == (18, "")
    assert json.loads(out) == {
        "schema": "uiprobe.error/1",
        "error": {
            "code": "state_failed",
            "message": "the dark mode needs Android 10 (API 29) or newer, and this"
            " device has API 28; nothing was changed",
            "details": {"state": "dark-mode", "reason": "unsupported", "api_level": 28},
        },
    }


def test_cli_the_help_names_every_value(capsys, monkeypatch):
    monkeypatch.setenv("COLUMNS", "200")
    assert cli.run(["dark-mode", "--help"]) == 0
    out = capsys.readouterr().out
    assert set(DARK_MODES) <= set(re.findall(r"[a-z-]+", out))
