"""The commands of ``stateset``: animations, dark-mode, font-size,
launch, rotation and vibrate."""

from __future__ import annotations

import argparse  # noqa: TC003 (the handlers take the parsed namespace)
import re
import shlex
from datetime import UTC, datetime

from adbwire._json import dumps
from adbwire.packagename import check_package
from stateset.animations import AnimationsChange  # noqa: TC001 (an annotation)
from stateset.apps import DEFAULT_LAUNCH_TIMEOUT
from stateset.darkmode import DarkModeChange  # noqa: TC001 (an annotation)
from stateset.device import Device
from stateset.fontsize import FontSizeChange  # noqa: TC001 (an annotation)
from stateset.launch import MAX_LAUNCH_TIMEOUT
from stateset.rotation import RotationChange  # noqa: TC001 (an annotation)
from stateset.vibrate import DEFAULT_VIBRATE_MS
from uiprobe._clishared import _emit, _single_serial, _UsageError

ACTION_SCHEMA = "uiprobe.action/1"


_MAX_TIMEOUT_TEXT = 32


# A word that needs no quotes in sh, cmd and PowerShell.
_PLAIN_WORD = re.compile(r"[A-Za-z0-9_.:=/-]+")


# What one of these shells does not take as it is between double quotes.
_NOT_IN_QUOTES = re.compile(r'["$`!\\\n]')


_TIMEOUT_TEXT = re.compile(r"[0-9]+(?:\.[0-9]+)?")


def _parse_timeout(value: str | None) -> float:
    """Read ``--timeout``: a plain decimal number of seconds from 0 to 600.

    It has at most 32 characters. The range is checked on the exact decimal
    value, so a number just above 600 is refused even when it rounds to 600.
    """
    if value is None:
        return DEFAULT_LAUNCH_TIMEOUT
    shown = value if len(value) <= 40 else value[:40] + "..."
    msg = (
        "--timeout needs a plain decimal number of seconds from 0 to 600 (at"
        f" most {_MAX_TIMEOUT_TEXT} characters), not {shown!r}"
    )
    if len(value) > _MAX_TIMEOUT_TEXT or not _TIMEOUT_TEXT.fullmatch(value):
        raise _UsageError(msg)
    whole, _, fraction = value.partition(".")
    limit = int(MAX_LAUNCH_TIMEOUT)
    if int(whole) > limit or (int(whole) == limit and fraction.strip("0")):
        raise _UsageError(msg)
    return float(value)


def _cmd_launch(args: argparse.Namespace) -> int:
    package = check_package(args.package)
    timeout = _parse_timeout(args.timeout)
    device = Device(
        _single_serial(args),
        adb_server=args.adb_server,
        adb=args.adb,
        start_server=args.start_server,
    )
    device.launch(package, restart=args.restart, timeout=timeout)
    if args.json:
        payload: dict[str, object] = {
            "schema": ACTION_SCHEMA,
            "action": "launch",
            "package": package,
            "device": {"serial": device.serial},
            "restart": args.restart,
            "captured_at": datetime.now(UTC).astimezone().isoformat(timespec="seconds"),
        }
        _emit(dumps(payload))
    else:
        _emit(f"launched {package}")
    return 0


def _quoted(word: str) -> str:
    """Return `word` as one word of a command line.

    Double quotes are read alike by sh, cmd and PowerShell, for a serial with a
    space for example. A word with one of the characters of `_NOT_IN_QUOTES`, which
    no serial or address is known to have, is quoted for sh.
    """
    if _PLAIN_WORD.fullmatch(word):
        return word
    if _NOT_IN_QUOTES.search(word):
        return shlex.quote(word)
    return f'"{word}"'


def _command_for(
    args: argparse.Namespace, device: Device, command: str, value: str
) -> str:
    """The `command` that sets `value` on the same device, through the same
    server: without these options it could mean another one. ``--adb`` is left
    out: it chooses no device, and a path cannot be quoted alike for each shell."""
    serial = device.serial
    # A serial that starts with a hyphen has to stand in one word with the option.
    chosen = [f"--serial={serial}"] if serial.startswith("-") else ["-s", serial]
    # The server too, the default one as well: a variable set later could name
    # another. `Device` has no public name for its address.
    address = device._client.address  # noqa: SLF001
    words = ["stateset", *chosen, "--adb-server", str(address)]
    if not args.start_server:
        words.append("--no-start-server")
    return " ".join(_quoted(word) for word in [*words, command, value])


def _print_change(
    args: argparse.Namespace,
    device: Device,
    command: str,
    change: AnimationsChange | DarkModeChange | FontSizeChange | RotationChange,
) -> None:
    """Print what `command` did."""
    if args.json:
        payload: dict[str, object] = {
            "schema": ACTION_SCHEMA,
            "action": command,
            "before": change.before,
            "after": change.after,
            "changed": change.changed,
            "device": {"serial": device.serial},
        }
        _emit(dumps(payload))
    elif change.changed:
        _emit(f"{command}: {change.before} -> {change.after}")
        way_back = _command_for(args, device, command, str(change.before))
        _emit(f"to put it back: {way_back}")
    else:
        _emit(f"{command}: {change.after} (no change)")


def _cmd_rotation(args: argparse.Namespace) -> int:
    device = Device(
        _single_serial(args),
        adb_server=args.adb_server,
        adb=args.adb,
        start_server=args.start_server,
    )
    _print_change(args, device, "rotation", device.set_rotation(args.rotation))
    return 0


def _cmd_dark_mode(args: argparse.Namespace) -> int:
    device = Device(
        _single_serial(args),
        adb_server=args.adb_server,
        adb=args.adb,
        start_server=args.start_server,
    )
    _print_change(args, device, "dark-mode", device.set_dark_mode(args.mode))
    return 0


def _cmd_animations(args: argparse.Namespace) -> int:
    device = Device(
        _single_serial(args),
        adb_server=args.adb_server,
        adb=args.adb,
        start_server=args.start_server,
    )
    _print_change(args, device, "animations", device.set_animations(args.value))
    return 0


def _cmd_font_size(args: argparse.Namespace) -> int:
    device = Device(
        _single_serial(args),
        adb_server=args.adb_server,
        adb=args.adb,
        start_server=args.start_server,
    )
    _print_change(args, device, "font-size", device.set_font_size(args.size))
    return 0


def _cmd_vibrate(args: argparse.Namespace) -> int:
    # Every --ms was checked as it was read (`_vibrate_ms`); the last one counts.
    duration: int = DEFAULT_VIBRATE_MS if args.ms is None else args.ms
    device = Device(
        _single_serial(args),
        adb_server=args.adb_server,
        adb=args.adb,
        start_server=args.start_server,
    )
    sent = device.vibrate(duration)
    if args.json:
        payload: dict[str, object] = {
            "schema": ACTION_SCHEMA,
            "action": "vibrate",
            "duration_ms": duration,
            "api_level": sent.api_level,
            "command": sent.command,
            "device": {"serial": device.serial},
        }
        _emit(dumps(payload))
    else:
        _emit(f"sent a {duration} ms vibration (API {sent.api_level}): {sent.command}")
    return 0
