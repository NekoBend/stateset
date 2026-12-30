"""Tests for `ClipAndroid`, the fake device of the clipboard tests.

It is spoken to through a plain `AdbClient`: what it admits, how many bytes of
the input it takes for the helper's file, and what it does when a test has it
fail.
"""

from __future__ import annotations

import socket
from typing import TYPE_CHECKING

import pytest

from adbwire.adb import STREAM_RESET, AdbClient, ExecStream, resolve_server_address
from adbwire.errors import AdbError
from tests.clip_device import COMMAND, JAR, JAR_SIZE, ClipAndroid
from tests.fake_device import El, Screen

if TYPE_CHECKING:
    from collections.abc import Iterator

    from tests.adbwire.fake_adb_server import FakeAdbServer, Stream

SERIAL = "emulator-5554"
SCREENS = (Screen("main", "com.example.shop/.Main", (El((0, 0, 100, 100), text="A"),)),)
# Not the real file: every byte value is in it, line feeds too.
FILE = (bytes(range(256)) * 12)[:JAR_SIZE]
WORD = b"uiprobe-placed"


@pytest.fixture
def android(fake_adb) -> ClipAndroid:
    return ClipAndroid(fake_adb, SERIAL, SCREENS, start="main")


@pytest.fixture
def client(fake_adb) -> AdbClient:
    return AdbClient(resolve_server_address(fake_adb.address), start_server=False)


@pytest.fixture
def stream(android, client) -> Iterator[ExecStream]:
    """The running command; closed before the fake server stops."""
    assert android.serial == SERIAL
    with client.open_exec(SERIAL, COMMAND) as stream:
        yield stream


def ended(android: ClipAndroid) -> bool:
    return android.ended.wait(5.0)


# --- how much of the input is the file ---


def test_the_file_is_exactly_its_size_and_not_one_byte_less(android, stream):
    stream.send(FILE[:-1])
    with pytest.raises(AdbError) as caught:
        stream.read_line(0.1)
    assert caught.value.details["reason"] == "timeout"
    assert android.placed == []
    stream.send(FILE[-1:])
    assert stream.read_line(5.0) == WORD
    assert android.placed == [FILE]


@pytest.mark.parametrize("at_once", [True, False], ids=["in one piece", "apart"])
def test_what_follows_the_file_is_the_helpers_input(android, stream, at_once):
    if at_once:
        stream.send(FILE + b"text\nx")
        assert stream.read_line(5.0) == WORD
    else:
        stream.send(FILE)
        assert stream.read_line(5.0) == WORD
        stream.send(b"text\n")
        stream.send(b"x")
    assert stream.read_line(5.0) == b"ok"
    assert stream.read_line(5.0) == b"cleared"
    assert android.placed == [FILE]
    assert android.clipboard_log == ["set", "cleared"]


def test_the_helper_of_a_test_gets_every_byte_after_the_file(fake_adb, client):
    rest: list[bytes | None] = []

    def helper(stream: Stream) -> None:
        rest.extend([stream.read_line(), stream.read_line()])

    android = ClipAndroid(fake_adb, SERIAL, SCREENS, start="main", helper=helper)
    with client.open_exec(SERIAL, COMMAND) as stream:
        stream.send(FILE + b"\none\ntwo")
        stream._sock.shutdown(socket.SHUT_WR)
        assert stream.read_line(5.0) == WORD
        assert stream.read_line(5.0) is None
    assert ended(android)
    assert rest == [b"", b"one"]


def test_an_input_that_ends_early_runs_no_helper(android, stream):
    # As in a real shell (tests/test_clipboard.py): the end of the input is no
    # failure of the command, but what it wrote cannot be loaded.
    stream.send(FILE[:-1])
    stream._sock.shutdown(socket.SHUT_WR)
    assert stream.read_line(5.0) == WORD
    line = stream.read_line(5.0)
    assert line is not None
    assert line.startswith(b"Error: ")
    assert stream.read_line(5.0) is None
    assert android.placed == []
    assert android.helper_starts == 0
    assert android._files[JAR] == FILE[:-1]  # as much of the file as came


# --- what is admitted ---


@pytest.mark.parametrize(
    "command",
    [
        f"CLASSPATH={JAR} app_process / uiprobe.ClipHelper",
        COMMAND.replace("2990", "2989"),
        COMMAND.replace("umask 077; ", ""),
        COMMAND.replace("set -C; ", ""),
        f"true; {COMMAND}",
        f"{COMMAND} x",
        f"{COMMAND}\n",
    ],
    ids=["old", "count", "no umask", "no set", "before", "after", "line feed"],
)
def test_only_the_exact_command_is_admitted(android, client, fake_adb, command):
    assert command != COMMAND
    with pytest.raises(AdbError, match="not allowed by the test"):
        client.open_exec(SERIAL, command)
    assert fake_adb.unexpected == [f"exec:{command}"]
    assert android.helper_starts == 0
    fake_adb.unexpected.clear()  # expected here


def test_the_command_is_not_admitted_as_a_shell_request(android, client, fake_adb):
    with pytest.raises(AdbError, match="not allowed by the test"):
        client.shell(SERIAL, COMMAND)
    assert fake_adb.unexpected == [f"shell:{COMMAND}"]
    assert android.placed == []
    fake_adb.unexpected.clear()  # expected here


def test_a_file_through_sync_is_not_admitted(android, client, fake_adb):
    with pytest.raises(AdbError):
        client.push(SERIAL, JAR, FILE)
    assert fake_adb.unexpected == [f"sync: (for {SERIAL})"]
    assert android.pushed == []
    assert JAR not in android._files
    fake_adb.unexpected.clear()  # expected here


# --- what a test can have it do ---


def test_the_hook_runs_when_the_file_is_there_and_before_the_line(android, stream):
    seen = []
    android.placed_hook = lambda: seen.append(android._files[JAR])
    stream.send(FILE)
    assert stream.read_line(5.0) == WORD
    assert seen == [FILE]


def test_noise_comes_before_the_line(android, stream):
    android.noise = b"one\ntwo\n"
    stream.send(FILE)
    assert [stream.read_line(5.0) for _ in range(3)] == [b"one", b"two", WORD]


def test_a_file_that_is_not_written_ends_the_stream_without_a_word(android, stream):
    android.write_fault = "not written"
    stream.send(FILE)
    assert stream.read_line(5.0) is None
    assert android.placed == []
    assert JAR not in android._files
    assert android.helper_starts == 0


def test_a_silent_device_keeps_the_file_and_what_comes_after_it(android, stream):
    android.write_fault = "silent"
    stream.send(FILE + b"text\n")
    with pytest.raises(AdbError) as caught:
        stream.read_line(0.1)
    assert caught.value.details["reason"] == "timeout"
    stream.close()
    assert ended(android)
    assert android.placed == [FILE]
    assert android.late_input == b"text\n"
    assert android.helper_starts == 0


@pytest.mark.parametrize("fault", ["ends", "resets"])
def test_a_stream_that_breaks_while_the_file_is_read(
    fake_adb: FakeAdbServer, client: AdbClient, fault
):
    android = ClipAndroid(fake_adb, SERIAL, SCREENS, start="main")
    android.write_fault = fault
    with client.open_exec(SERIAL, COMMAND) as stream:
        # Only the half that is read: with more, an end could be a reset too.
        stream.send(FILE[: JAR_SIZE // 2])
        if fault == "ends":
            assert stream.read_line(5.0) is None
        else:
            with pytest.raises(AdbError) as caught:
                stream.read_line(5.0)
            assert caught.value.details["reason"] == STREAM_RESET
    assert ended(android)
    assert android.placed == []
    assert android._files[JAR] == FILE[: JAR_SIZE // 2]
    assert android.helper_starts == 0
