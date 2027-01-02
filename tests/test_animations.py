"""Tests for `Device.set_animations` and ``stateset animations``.

The commands are typed out here, and the tests check the whole ordered command
log the fake server received.
"""

from __future__ import annotations

import json
import shlex
from typing import TYPE_CHECKING

import pytest

from adbwire.errors import AdbError, DeviceNotFoundError, DeviceOfflineError
from adbwire.select import IDENTITY_COMMAND
from stateset import (
    MAX_ANIMATION_SCALE,
    AnimationsChange,
    Device,
    StateFailedError,
    cli,
)
from tests.adbwire.fake_adb_server import Reset
from tests.animations_device import KEYS, READ, AnimationsAndroid
from tests.fake_device import El, Screen, assert_no_resend_after_drop
from tests.pin_requests import violations

if TYPE_CHECKING:
    from tests.adbwire.fake_adb_server import FakeAdbServer

SERIAL = "emulator-5554"
TRANSPORT = 7
SCREENS = (Screen("main", "com.example.shop/.Main", (El((0, 0, 100, 100), text="A"),)),)

# The upper limit of a factor.
TOP = 10

ON = ("1.0", "1.0", "1.0")
OFF = ("0.0", "0.0", "0.0")
UNSET = (None, None, None)
# As a message names the settings that are all 1.0.
WAS_ON = (
    "on (window_animation_scale 1.0, transition_animation_scale 1.0,"
    " animator_duration_scale 1.0)"
)
MAY_HAVE = f"; the setting of the animations may have changed: at first it was {WAS_ON}"
MAY_BE_BACK = (
    "; the setting of the animations may or may not have been put back: at first it"
    f" was {WAS_ON}"
)
NOT_PUT_BACK = (
    f"; the setting of the animations was not put back: at first it was {WAS_ON}"
)
FORM = (
    f"on, off or three plain decimal numbers from 0 to {TOP} (each at most 32"
    " characters) with commas between them, such as 1.0,0.5,1.0"
)


def write(*scales: str) -> str:
    """The one request that writes the three settings."""
    commands = (
        f"settings put global {key} {text}"
        for key, text in zip(KEYS, scales, strict=True)
    )
    return " && ".join(commands) + "; echo uiprobe-exit:$?"


def settings(*scales: str | None) -> dict[str, str | None]:
    return dict(zip(KEYS, scales, strict=True))


def make(
    fake_adb: FakeAdbServer, scales: tuple[str | None, ...] = ON
) -> AnimationsAndroid:
    window, transition, animator = scales
    return AnimationsAndroid(
        fake_adb,
        SERIAL,
        SCREENS,
        start="main",
        transport_id=TRANSPORT,
        window=window,
        transition=transition,
        animator=animator,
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


def test_the_requests_word_for_word(fake_adb):
    make(fake_adb)
    connect(fake_adb).set_animations("off")
    assert sent(fake_adb) == [
        "settings get global window_animation_scale; echo uiprobe-exit:$?;"
        " settings get global transition_animation_scale; echo uiprobe-exit:$?;"
        " settings get global animator_duration_scale; echo uiprobe-exit:$?",
        "settings put global window_animation_scale 0.0 &&"
        " settings put global transition_animation_scale 0.0 &&"
        " settings put global animator_duration_scale 0.0; echo uiprobe-exit:$?",
        "settings get global window_animation_scale; echo uiprobe-exit:$?;"
        " settings get global transition_animation_scale; echo uiprobe-exit:$?;"
        " settings get global animator_duration_scale; echo uiprobe-exit:$?",
    ]


# --- each value ---


@pytest.mark.parametrize(
    ("old", "value", "written", "before", "after"),
    [
        (ON, "off", OFF, "on", "off"),
        (OFF, "on", ON, "off", "on"),
        (ON, "0,0,0", OFF, "on", "off"),
        (OFF, "1,1,1", ON, "off", "on"),
        (ON, "1.0,0.5,1.0", ("1.0", "0.5", "1.0"), "on", "1.0,0.5,1.0"),
        (OFF, "2,0,00.50", ("2.0", "0.0", "0.5"), "off", "2.0,0.0,0.5"),
        (ON, f"{TOP},0,1", (f"{TOP}.0", "0.0", "1.0"), "on", f"{TOP}.0,0.0,1.0"),
    ],
)
def test_each_value_is_set_and_put_back(fake_adb, old, value, written, before, after):
    android = make(fake_adb, old)
    with connect(fake_adb).set_animations(value) as change:
        assert isinstance(change, AnimationsChange)
        assert (change.before, change.after) == (before, after)
        assert change.changed
        assert repr(change) == (
            f"AnimationsChange(before={before!r}, after={after!r}, changed=True)"
        )
        assert android.scales == written
    assert android.scales == old
    assert sent(fake_adb) == [READ, write(*written), READ, READ, write(*old), READ]


@pytest.mark.parametrize(
    ("old", "value", "shown"),
    [
        (ON, "on", "on"),
        (("1", "1.0", "1.00"), "on", "on"),
        (UNSET, "on", "on"),
        ((None, "1", "1.00"), "1,1.0,1.00", "on"),
        (OFF, "off", "off"),
        (("0", "0.0", "0.00"), "off", "off"),
        (("0", "0.0", "0"), "0.000,0,0.0", "off"),
        (("1.50", "0.5", None), "1.5,0.50,1", "1.5,0.5,1.0"),
    ],
)
def test_the_value_that_is_there_sends_no_change(fake_adb, old, value, shown):
    android = make(fake_adb, old)
    with connect(fake_adb).set_animations(value) as change:
        assert (change.before, change.after, change.changed) == (shown, shown, False)
        assert repr(change) == (
            f"AnimationsChange(before={shown!r}, after={shown!r}, changed=False)"
        )
    assert sent(fake_adb) == [READ]
    assert android.scales == old


@pytest.mark.parametrize(
    ("old", "shown"),
    [
        (ON, "on"),
        (OFF, "off"),
        (("0", "0", "0"), "off"),
        (UNSET, "on"),
        ((None, "0", None), "1.0,0.0,1.0"),
        (("0.50", None, "2"), "0.5,1.0,2.0"),
        (("0", "0", None), "0.0,0.0,1.0"),
    ],
)
def test_what_was_before_is_shown_as_a_value(fake_adb, old, shown):
    make(fake_adb, old)
    assert connect(fake_adb).set_animations("3,3,3").before == shown


@pytest.mark.parametrize("other", [0, 1, 2])
@pytest.mark.parametrize(
    ("text", "value", "word"), [("0.5", "on", "on"), (None, "off", "off")]
)
def test_one_setting_that_differs_sends_the_change(fake_adb, other, text, value, word):
    wanted = ON if value == "on" else OFF
    old = tuple(text if at == other else one for at, one in enumerate(wanted))
    android = make(fake_adb, old)
    change = connect(fake_adb).set_animations(value)
    assert (change.changed, change.after) == (True, word)
    assert android.scales == wanted
    assert sent(fake_adb) == [READ, write(*wanted), READ]


def test_the_limit_is_10():
    assert MAX_ANIMATION_SCALE == 10


# --- a bad argument ---


@pytest.mark.parametrize("value", [None, True, 0, 1.0, b"off", ["on"], ("1",) * 3])
def test_a_value_that_is_no_str_contacts_nothing(fake_adb, value):
    make(fake_adb)
    device = connect(fake_adb)
    before = list(fake_adb.requests)
    with pytest.raises(TypeError) as info:
        device.set_animations(value)
    assert str(info.value) == f"animations must be a str, not {type(value).__name__}"
    assert fake_adb.requests == before


BAD = [
    "",
    "ON",
    "Off",
    "1",
    "1,1",
    "1,1,1,1",
    "1,1,1,",
    "-1,0,0",
    f"{TOP + 1},0,0",
    f"{TOP}.01,0,0",
    f"{TOP}.0000000000000001,0,0",
    "1e1,0,0",
    " 1,1,1",
    "1, 1,1",
    "nan,0,0",
    "inf,0,0",
    "+1,0,0",
    "1.,0,0",
    ".5,0,0",
    "\uff11,1,1",
    "\u0661,1,1",
    "1." + "0" * 31 + ",1,1",
    "on\n",
    "1,1,1\n",
]


@pytest.mark.parametrize("value", BAD, ids=ascii)
def test_a_bad_value_contacts_nothing(fake_adb, value):
    make(fake_adb)
    device = connect(fake_adb)
    before = list(fake_adb.requests)
    with pytest.raises(ValueError, match="animations must be ") as info:
        device.set_animations(value)
    shown = ascii(value[:40]) + ("..." if len(value) > 40 else "")
    assert str(info.value) == f"animations must be {FORM}, not {shown}"
    assert fake_adb.requests == before


def test_a_long_bad_value_is_cut_in_the_message(fake_adb):
    make(fake_adb)
    with pytest.raises(ValueError, match="animations must be ") as info:
        connect(fake_adb).set_animations("x" * 100)
    assert str(info.value).endswith(f", not '{'x' * 40}'...")


@pytest.mark.parametrize(
    ("value", "factor"),
    [
        ("0", "0.0"),
        (str(TOP), f"{TOP}.0"),
        (f"{TOP}.0", f"{TOP}.0"),
        ("1." + "0" * 30, "1.0"),
        ("0" * 31 + "2", "2.0"),
    ],
)
def test_a_number_at_an_edge_is_accepted(fake_adb, value, factor):
    android = make(fake_adb, ("0.5", "0.5", "0.5"))
    connect(fake_adb).set_animations(f"{value},{value},{value}")
    assert android.scales == (factor,) * 3


# More digits than a Python float keeps.
FINE = "1.0000000000000001"


def test_every_digit_of_a_factor_counts(capsys, fake_adb):
    android = make(fake_adb)
    change = connect(fake_adb).set_animations(f"{FINE},1,1")
    assert (change.before, change.after) == ("on", f"{FINE},1.0,1.0")
    assert sent(fake_adb) == [READ, write(FINE, "1.0", "1.0"), READ]
    code, out, err = invoke(capsys, fake_adb, "animations", "on")
    assert (code, err) == (0, "")
    assert out.startswith(f"animations: {FINE},1.0,1.0 -> on\n")
    assert out.endswith(f' animations "{FINE},1.0,1.0"\n')
    assert android.scales == ON


# --- a reply that cannot be read ---


def reply(*scales: str) -> bytes:
    return "".join(f"{text}\nuiprobe-exit:0\n" for text in scales).encode()


UNREADABLE = {
    "garbage": b"garbage\n",
    "empty": b"",
    "missing-line": b"1.0\nuiprobe-exit:0\nuiprobe-exit:0\n1.0\nuiprobe-exit:0\n",
    "two-settings": reply("1.0", "1.0"),
    "four-settings": reply("1.0", "1.0", "1.0", "1.0"),
    "no-value": reply("1.0", "", "1.0"),
    "text": reply("1.0", "1.0", "fast"),
    "negative": reply("-1.0", "1.0", "1.0"),
    "too-large": reply("1.0", f"{TOP}.5", "1.0"),
    "just-too-large": reply("1.0", f"{TOP}.0000000000000001", "1.0"),
    "carriage-return": reply("1.0", "1.0", "1.0\r"),
    "carriage-returns-of-two": reply("1.0\r", "1.0\r", "1.0"),
    "33-characters": reply("1." + "0" * 31, "1.0", "1.0"),
    "failed": reply("1.0", "1.0") + b"1.0\nuiprobe-exit:1\n",
    "two-lines": reply("1.0\n1.0", "1.0", "1.0"),
    "cut": reply(*ON)[:-1],
}


@pytest.mark.parametrize("name", UNREADABLE)
def test_an_unreadable_reply_before_changes_nothing(fake_adb, name):
    android = make(fake_adb)
    android.read_replies[1] = UNREADABLE[name]
    with pytest.raises(StateFailedError) as info:
        connect(fake_adb).set_animations("off")
    assert info.value.message == (
        "the settings of the animations could not be read; nothing was changed"
    )
    details = dict(info.value.details)
    assert bool(details.pop("output", "")) is bool(UNREADABLE[name])
    assert details == {"state": "animations", "reason": "unreadable_before"}
    assert sent(fake_adb) == [READ]


@pytest.mark.parametrize("name", UNREADABLE)
def test_an_unreadable_reply_after_says_what_was_before(fake_adb, name):
    android = make(fake_adb)
    android.read_replies[2] = UNREADABLE[name]
    with pytest.raises(StateFailedError) as info:
        connect(fake_adb).set_animations("off")
    assert info.value.message == (
        "the change was sent, but the settings of the animations could not be read"
        f" after it; at first it was {WAS_ON}"
    )
    details = dict(info.value.details)
    first_line = UNREADABLE[name].decode().split("\r")[0].split("\n")[0]
    assert str(details.pop("output", "")).startswith(first_line)
    assert ("output" in info.value.details) is bool(UNREADABLE[name])
    assert details == {
        "state": "animations",
        "reason": "unreadable_after",
        "before": "on",
        "before_settings": settings(*ON),
    }
    assert sent(fake_adb) == [READ, write(*OFF), READ]


@pytest.mark.parametrize("number", [1, 2])
def test_the_whole_reply_that_cannot_be_read_is_in_the_details(fake_adb, number):
    android = make(fake_adb)
    android.read_replies[number] = UNREADABLE["text"]
    with pytest.raises(StateFailedError) as info:
        connect(fake_adb).set_animations("off")
    lines = ("1.0", "uiprobe-exit:0", "1.0", "uiprobe-exit:0", "fast", "uiprobe-exit:0")
    assert info.value.details["output"] == r"\n".join(lines)


# --- a change that did not work ---


@pytest.mark.parametrize(
    ("parts", "now", "word"),
    [
        (0, ON, "on"),
        (1, ("0.0", "1.0", "1.0"), "0.0,1.0,1.0"),
        (2, ("0.0", "0.0", "1.0"), "0.0,0.0,1.0"),
    ],
    ids=["ignored", "one-written", "two-written"],
)
def test_a_write_that_did_not_take_all_is_not_changed(fake_adb, parts, now, word):
    android = make(fake_adb)
    if parts:
        android.written_parts = parts
    else:
        android.write_ignored = True
    with pytest.raises(StateFailedError) as info:
        connect(fake_adb).set_animations("off")
    shown = ", ".join(f"{key} {text}" for key, text in settings(*now).items())
    assert info.value.message == (
        "the change was sent, but the settings of the animations are not the ones"
        f" asked for: now {word} ({shown}), at first it was {WAS_ON}"
    )
    expected = {
        "state": "animations",
        "reason": "not_changed",
        "before": "on",
        "before_settings": settings(*ON),
        "after": word,
        "after_settings": settings(*now),
    }
    if parts:
        expected["output"] = "uiprobe-exit:1"
    assert info.value.details == expected
    assert sent(fake_adb) == [READ, write(*OFF), READ]


@pytest.mark.parametrize(
    ("old", "value", "wanted", "text"),
    [
        (ON, "off", OFF, "1.0"),
        (ON, "off", OFF, "0"),
        (ON, "off", OFF, None),
        # Not there counts as 1.0 before a change, but it is not what was written.
        (OFF, "on", ON, None),
    ],
)
@pytest.mark.parametrize("other", [0, 1, 2])
def test_one_setting_without_the_written_text_is_not_changed(
    fake_adb, other, old, value, wanted, text
):
    android = make(fake_adb, old)
    now = tuple(text if at == other else one for at, one in enumerate(wanted))

    def rewrite(kind: str) -> None:
        if kind == "write":
            android.window, android.transition, android.animator = now

    android.after_request = rewrite
    with pytest.raises(StateFailedError) as info:
        connect(fake_adb).set_animations(value)
    assert info.value.details["reason"] == "not_changed"
    assert info.value.details["after_settings"] == settings(*now)


def test_replies_with_crlf_are_read(fake_adb):
    android = make(fake_adb)
    for number, scales in ((1, ON), (2, OFF)):
        android.read_replies[number] = reply(*scales).replace(b"\n", b"\r\n")
    change = connect(fake_adb).set_animations("off")
    assert (change.before, change.after) == ("on", "off")


def test_the_output_of_a_failed_change_is_in_the_details(fake_adb):
    android = make(fake_adb)
    android.write_ignored = True
    android.write_reply = b"Invalid value\nuiprobe-exit:255\n"
    with pytest.raises(StateFailedError) as info:
        connect(fake_adb).set_animations("off")
    assert "Invalid value" in str(info.value.details["output"])


def test_the_settings_decide_when_the_change_reports_no_success(fake_adb):
    android = make(fake_adb)
    android.write_reply = b"uiprobe-exit:1\n"
    assert connect(fake_adb).set_animations("off").changed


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
        connect(fake_adb).set_animations("off")
    assert info.value.message.endswith(MAY_HAVE)
    assert info.value.details["state"] == "animations"
    assert info.value.details["before"] == "on"
    assert info.value.details["before_settings"] == settings(*ON)
    assert info.value.details["may_have_changed"] is True
    expected = [READ, write(*OFF)] + [READ] * (fault == "read-lost")
    assert sent(fake_adb) == expected
    assert_no_resend_after_drop(android, fake_adb)


@pytest.mark.parametrize("number", [1, 3], ids=["change", "putting-back"])
def test_a_change_that_was_not_sent(fake_adb, number):
    android = make(fake_adb)
    request = f"host:transport:{SERIAL}"

    def arm(kind: str) -> None:
        if kind == "read" and android.animation_reads == number:
            fake_adb.reset(request)

    android.after_request = arm
    with pytest.raises(AdbError) as info, connect(fake_adb).set_animations("off"):
        pass
    assert "may_have_changed" not in info.value.details
    if number == 1:
        assert info.value.details == {"request": request}
        assert sent(fake_adb) == [READ]
    else:
        assert info.value.message.endswith(NOT_PUT_BACK)
        assert sent(fake_adb) == [READ, write(*OFF), READ, READ]


# --- with ---


@pytest.mark.parametrize(
    ("old", "back"),
    [
        (("1.00", "0.50", "01.5"), ("1.00", "0.50", "01.5")),
        # Android would go on with the last factor of a setting that is deleted.
        (("1.00", "0.50", None), ("1.00", "0.50", "1.0")),
        (UNSET, ON),
        (("0", None, "1"), ("0", "1.0", "1")),
    ],
)
def test_with_puts_back_the_texts_and_1_for_a_setting_that_was_not_there(
    fake_adb, old, back
):
    android = make(fake_adb, old)
    with connect(fake_adb).set_animations("off"):
        pass
    assert android.scales == back
    assert sent(fake_adb) == [READ, write(*OFF), READ, READ, write(*back), READ]


def test_with_puts_back_when_the_block_raises(fake_adb):
    android = make(fake_adb, ("1.00", "0.50", None))
    error = LookupError("from the block")
    with pytest.raises(LookupError) as info, connect(fake_adb).set_animations("off"):
        raise error
    assert info.value is error
    assert android.scales == ("1.00", "0.50", "1.0")
    assert not hasattr(error, "__notes__")


@pytest.mark.parametrize(
    ("now", "word"),
    [
        (("2.0", "0.0", "0.0"), "2.0,0.0,0.0"),
        (("0.0", "2.0", "0.0"), "0.0,2.0,0.0"),
        (("0.0", "0.0", "2.0"), "0.0,0.0,2.0"),
        ((None, "0.0", "0.0"), "1.0,0.0,0.0"),
        (("0.0", "0.0", None), "0.0,0.0,1.0"),
        # The same factor, written in another way.
        (("0", "0.0", "0.0"), "off"),
        (("0.0", "0.0", "0.00"), "off"),
    ],
)
def test_with_leaves_settings_that_were_changed_meanwhile(fake_adb, now, word):
    android = make(fake_adb)
    with (
        pytest.raises(StateFailedError) as info,
        connect(fake_adb).set_animations("off"),
    ):
        android.window, android.transition, android.animator = now
    shown = ", ".join(
        f"{key} {'null' if text is None else text}"
        for key, text in settings(*now).items()
    )
    assert info.value.message == (
        "the settings of the animations were changed meanwhile and are left as they"
        f" are: now {word} ({shown}), at first it was {WAS_ON}"
    )
    assert info.value.details == {
        "state": "animations",
        "reason": "changed_meanwhile",
        "before": "on",
        "before_settings": settings(*ON),
        "after": word,
        "after_settings": settings(*now),
    }
    assert android.scales == now
    assert sent(fake_adb) == [READ, write(*OFF), READ, READ]


@pytest.mark.parametrize("other", [0, 1, 2])
def test_with_leaves_a_setting_that_was_deleted_after_on(fake_adb, other):
    android = make(fake_adb, OFF)
    now = tuple(None if at == other else "1.0" for at in range(3))
    with (
        pytest.raises(StateFailedError) as info,
        connect(fake_adb).set_animations("on"),
    ):
        android.window, android.transition, android.animator = now
    assert info.value.details["reason"] == "changed_meanwhile"
    assert android.scales == now
    assert sent(fake_adb) == [READ, write(*ON), READ, READ]


def test_with_leaves_a_setting_with_a_carriage_return(fake_adb):
    android = make(fake_adb)
    with (
        pytest.raises(StateFailedError) as info,
        connect(fake_adb).set_animations("off"),
    ):
        android.animator = "0.0\r"
    assert info.value.details["reason"] == "unreadable_before"
    assert info.value.message.endswith(NOT_PUT_BACK)
    assert android.scales == ("0.0", "0.0", "0.0\r")
    assert sent(fake_adb) == [READ, write(*OFF), READ, READ]


def test_a_putting_back_that_wrote_only_one(fake_adb):
    old = ("0.50", None, "2")
    android = make(fake_adb, old)
    with (
        pytest.raises(StateFailedError) as info,
        connect(fake_adb).set_animations("off"),
    ):
        android.written_parts = 1
    assert info.value.details == {
        "state": "animations",
        "reason": "not_changed",
        "before": "0.5,1.0,2.0",
        "before_settings": settings(*old),
        "after": "0.5,0.0,0.0",
        "after_settings": settings("0.50", "0.0", "0.0"),
        "output": "uiprobe-exit:1",
    }


PUTTING_BACK = {
    "dropped": MAY_BE_BACK,
    "ignored": "the change back was sent, but the settings of the animations are not"
    " the ones asked for: now off (window_animation_scale 0.0,"
    " transition_animation_scale 0.0, animator_duration_scale 0.0), at first it was"
    f" {WAS_ON}",
    "unreadable": NOT_PUT_BACK,
    "unreadable-after": "the change back was sent, but the settings of the animations"
    f" could not be read after it; at first it was {WAS_ON}",
}


@pytest.mark.parametrize("raises", [False, True], ids=["alone", "block-raised"])
@pytest.mark.parametrize("fault", PUTTING_BACK)
def test_a_putting_back_that_fails(fake_adb, fault, raises):
    android = make(fake_adb)
    change = connect(fake_adb).set_animations("off")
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
        assert note.startswith("putting the setting of the animations back failed: ")
    else:
        kind = AdbError if fault == "dropped" else StateFailedError
        with pytest.raises(kind) as failed, change:
            pass
        assert failed.value.details["before"] == "on"
        note = failed.value.message
    assert note.endswith(PUTTING_BACK[fault])
    assert sent(fake_adb).count(write(*ON)) == (fault != "unreadable")
    assert_no_resend_after_drop(android, fake_adb)


def test_a_second_with_does_nothing(fake_adb):
    make(fake_adb)
    change = connect(fake_adb).set_animations("off")
    with change:
        pass
    done = sent(fake_adb)
    assert len(done) == 6
    with change:
        pass
    assert sent(fake_adb) == done


# --- a pinned device ---


UNCLEAR = {
    "failed": b"uiprobe-exit:1\n",
    "empty": b"",
    "no-last-line-feed": b"uiprobe-exit:0",
}


@pytest.mark.parametrize("other_device", [False, True], ids=["same", "other"])
@pytest.mark.parametrize("answer", UNCLEAR)
def test_a_pinned_device_is_proven_again_after_an_unclear_change(
    fake_adb, answer, other_device
):
    android = make(fake_adb)
    device = connect(fake_adb)
    device.pin_transport()
    android.write_reply = UNCLEAR[answer]

    def swap(kind: str) -> None:
        if kind == "write" and other_device:
            android.boot_id = "00000000-0000-0000-0000-000000000000"

    android.after_request = swap
    expected = [IDENTITY_COMMAND, READ, write(*OFF), IDENTITY_COMMAND]
    if other_device:
        with pytest.raises(DeviceNotFoundError) as info:
            device.set_animations("off")
        assert info.value.message.endswith(MAY_HAVE)
    else:
        assert device.set_animations("off").changed
        expected.append(READ)
    assert sent(fake_adb) == expected
    assert violations(fake_adb.requests, TRANSPORT) == []


@pytest.mark.parametrize("other_device", [False, True], ids=["same", "other"])
@pytest.mark.parametrize("answer", UNCLEAR)
def test_a_pinned_device_is_proven_again_after_an_unclear_putting_back(
    fake_adb, answer, other_device
):
    android = make(fake_adb)
    device = connect(fake_adb)
    device.pin_transport()
    change = device.set_animations("off")
    android.write_reply = UNCLEAR[answer]

    def swap(kind: str) -> None:
        if kind == "write" and other_device:
            android.boot_id = "00000000-0000-0000-0000-000000000000"

    android.after_request = swap
    expected = [IDENTITY_COMMAND, READ, write(*OFF), READ]
    expected += [READ, write(*ON), IDENTITY_COMMAND]
    if other_device:
        with pytest.raises(DeviceNotFoundError) as info, change:
            pass
        assert info.value.message.endswith(MAY_BE_BACK)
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
    ("old", "value", "shown", "word", "now", "back_to"),
    [
        (OFF, "on", "off", "off", "on", OFF),
        (
            ("1.0", "0.50", None),
            "off",
            "1.0,0.5,1.0",
            # In quotes: PowerShell can write the numbers anew without them.
            '"1.0,0.5,1.0"',
            "off",
            ("1.0", "0.5", "1.0"),
        ),
    ],
    ids=["off-on", "mixed"],
)
def test_cli_text_and_the_way_back_works(
    capsys, fake_adb, old, value, shown, word, now, back_to
):
    android = make(fake_adb, old)
    code, out, err = invoke(capsys, fake_adb, "animations", value)
    assert (code, err) == (0, "")
    back = f"stateset -s {SERIAL} --adb-server {fake_adb.address} animations {word}"
    assert out == f"animations: {shown} -> {now}\nto put it back: {back}\n"
    code, out, err = invoke(capsys, fake_adb, "animations", value)
    assert (code, out, err) == (0, f"animations: {now} (no change)\n", "")
    # The printed command, run as it stands.
    assert cli.run(shlex.split(back)[1:]) == 0
    assert android.scales == back_to
    assert capsys.readouterr().out.startswith(f"animations: {now} -> {shown}\n")


def test_cli_json(capsys, fake_adb):
    make(fake_adb)
    for before, changed in (("on", True), ("1.0,0.5,1.0", False)):
        argv = ("animations", "1,0.5,1", "--json")
        code, out, err = invoke(capsys, fake_adb, *argv)
        assert (code, err) == (0, "")
        assert json.loads(out) == {
            "schema": "uiprobe.action/1",
            "action": "animations",
            "before": before,
            "after": "1.0,0.5,1.0",
            "changed": changed,
            "device": {"serial": SERIAL},
        }


# A value that starts with a hyphen may be read as an option, depending on the
# version of Python: see the next two tests.
@pytest.mark.parametrize(
    "text", [value for value in BAD if not value.startswith("-")], ids=ascii
)
def test_cli_a_wrong_value_contacts_nothing(capsys, fake_adb, text):
    make(fake_adb)
    code, out, err = invoke(capsys, fake_adb, "animations", text)
    assert (code, out) == (2, "")
    shown = repr(text[:40]) + ("..." if len(text) > 40 else "")
    assert err == f"stateset: error: VALUE needs {FORM}, not {shown}\n"
    assert fake_adb.requests == []


def test_cli_a_negative_factor_contacts_nothing(capsys, fake_adb):
    make(fake_adb)
    code, out, err = invoke(capsys, fake_adb, "animations", "-1,0,0")
    assert (code, out) == (2, "")
    assert err.startswith("stateset: error: ")
    assert fake_adb.requests == []


def test_cli_a_negative_factor_after_two_hyphens_is_named(capsys, fake_adb):
    make(fake_adb)
    code, out, err = invoke(capsys, fake_adb, "animations", "--", "-1,0,0")
    assert (code, out) == (2, "")
    assert err == f"stateset: error: VALUE needs {FORM}, not '-1,0,0'\n"
    assert fake_adb.requests == []


def test_cli_a_failure_exits_with_18(capsys, fake_adb):
    android = make(fake_adb)
    android.write_ignored = True
    code, out, err = invoke(capsys, fake_adb, "animations", "off")
    assert (code, out) == (18, "")
    assert err.startswith(
        "stateset: error: the change was sent, but the settings of the animations"
    )


def test_cli_the_help_names_the_values(capsys, monkeypatch):
    monkeypatch.setenv("COLUMNS", "200")
    assert cli.run(["animations", "--help"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("usage: stateset animations ")
    text = " ".join(out.split())
    assert "off, on (the normal length, 1.0) or three factors with commas" in text
    assert (
        f"for example 1.0,0.5,1.0; each a plain decimal number from 0 to {TOP}," in text
    )
    assert "at most 32 characters, with a digit on each side of a decimal point" in text
    for key in KEYS:
        assert key in text
