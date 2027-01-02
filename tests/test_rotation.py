"""Tests for `Device.set_rotation` and ``stateset rotation``.

The commands are typed out here, and every test checks the whole ordered
command log the fake server received.
"""

from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING

import pytest

from adbwire.errors import AdbError
from adbwire.select import IDENTITY_COMMAND
from stateset import ROTATIONS, Device, RotationChange, StateFailedError, cli
from tests.adbwire.fake_adb_server import Reset
from tests.fake_device import El, Screen, assert_no_resend_after_drop
from tests.pin_requests import violations
from tests.rotation_device import READ, RotationAndroid
from uiprobe._clishared import EXIT_CODES

if TYPE_CHECKING:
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
FROM_AUTO = "before it was auto (accelerometer_rotation 1, user_rotation 0)"


def fixed_command(number: int) -> str:
    return f"{PUT_FIXED}{number} && {PUT_AUTO}0{END}"


AUTO_COMMAND = f"{PUT_AUTO}1{END}"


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


def sent(fake_adb: FakeAdbServer) -> list[str]:
    """Every command the server received, in order."""
    assert {(serial, kind) for serial, kind, _ in fake_adb.commands} <= {
        (SERIAL, "shell")
    }
    assert fake_adb.unexpected == []
    return [command for _, _, command in fake_adb.commands]


def test_the_values_are_these() -> None:
    assert (*WORDS, "auto") == ROTATIONS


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
        "settings get system accelerometer_rotation; echo uiprobe-exit:$?;"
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
) -> bytes:
    parts = zip((auto, fixed, size), status, strict=True)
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
    "size-status": reply(status=(0, 0, 255)),
    "cut": reply()[:-1],
    "cut-early": reply()[:20],
    "no-size": reply(size=""),
    "zero-width": reply(size="Physical size: 0x640"),
    "zero-height": reply(size="Physical size: 320x0"),
    "only-override": reply(size="Override size: 0x0"),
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
        "the change was sent, but the rotation could not be read after it; " + FROM_AUTO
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
        "the change was sent, but the rotation is not the one asked for: before"
        " auto (accelerometer_rotation 1, user_rotation 0), now auto"
        " (accelerometer_rotation 1, user_rotation 0)"
    )
    settings = {"accelerometer_rotation": 1, "user_rotation": 0}
    assert info.value.details == {
        "state": "rotation",
        "reason": "not_changed",
        "before": "auto",
        "before_settings": settings,
        "after": "auto",
        "after_settings": settings,
    }
    assert sent(fake_adb) == [READ, fixed_command(1), READ]


def test_a_write_of_which_only_the_first_part_worked(fake_adb):
    android = make(fake_adb)
    android.first_part_only = True
    with pytest.raises(StateFailedError) as info:
        connect(fake_adb).set_rotation("landscape")
    assert info.value.message == (
        "the change was sent, but the rotation is not the one asked for: before"
        " auto (accelerometer_rotation 1, user_rotation 0), now auto"
        " (accelerometer_rotation 1, user_rotation 1)"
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


def test_a_dropped_write_is_not_sent_again(fake_adb):
    android = make(fake_adb)
    android.drop_write = True
    with pytest.raises(AdbError) as info:
        connect(fake_adb).set_rotation("landscape")
    assert info.value.message.endswith("; the rotation may have changed")
    assert info.value.details["may_have_changed"] is True
    assert info.value.details["state"] == "rotation"
    assert sent(fake_adb) == [READ, fixed_command(1)]
    assert android.dropped == [fixed_command(1)]
    assert_no_resend_after_drop(android, fake_adb)
    assert (android.auto, android.fixed) == (0, 1)


def test_a_read_that_fails_after_the_write_says_it_may_have_changed(fake_adb):
    android = make(fake_adb)
    android.read_replies[2] = Reset()
    with pytest.raises(AdbError) as info:
        connect(fake_adb).set_rotation("landscape")
    assert info.value.message.endswith("; the rotation may have changed")
    assert info.value.details["may_have_changed"] is True
    assert info.value.details["state"] == "rotation"
    assert sent(fake_adb) == [READ, fixed_command(1), READ]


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
        "the rotation was changed meanwhile and is left as it is: now"
        " reverse-landscape (accelerometer_rotation 0, user_rotation 3), at first"
        " it was auto (accelerometer_rotation 1, user_rotation 0)"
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


@pytest.mark.parametrize("fault", ["changed_meanwhile", "dropped", "ignored"])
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
    assert note.startswith("the rotation was not put back: ")
    restore = f"{PUT_AUTO}1 && {PUT_FIXED}0{END}"
    expected = [READ, fixed_command(1), READ, READ]
    if fault != "changed_meanwhile":
        expected.append(restore)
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


def test_cli_text(capsys, fake_adb):
    make(fake_adb)
    code, out, err = invoke(capsys, fake_adb, "rotation", "landscape")
    assert (code, err) == (0, "")
    assert out == (
        "rotation: auto -> landscape\nto put it back: stateset rotation auto\n"
    )
    assert sent(fake_adb) == [READ, fixed_command(1), READ]
    code, out, err = invoke(capsys, fake_adb, "rotation", "landscape")
    assert (code, out, err) == (0, "rotation: landscape (no change)\n", "")
    assert sent(fake_adb) == [READ, fixed_command(1), READ, READ]


def test_cli_names_the_chosen_device_in_the_way_back(capsys, fake_adb):
    make(fake_adb)
    code, out, err = invoke(capsys, fake_adb, "-s", SERIAL, "rotation", "landscape")
    assert (code, err) == (0, "")
    assert out == (
        "rotation: auto -> landscape\n"
        f"to put it back: stateset -s {SERIAL} rotation auto\n"
    )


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
