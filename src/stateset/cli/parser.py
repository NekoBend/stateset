"""The parsers of the ``stateset`` commands."""

from __future__ import annotations

from typing import TYPE_CHECKING, Final

import stateset
from stateset.animations import _FORM, MAX_ANIMATION_SCALE, _parse_animations
from stateset.darkmode import DARK_MODES
from stateset.fontsize import MAX_FONT_SIZE, MIN_FONT_SIZE, _parse_font_size
from stateset.rotation import ROTATIONS
from stateset.vibrate import DEFAULT_VIBRATE_MS, MAX_VIBRATE_MS
from uiprobe._clishared import _add_common_options, _new_parser, _Parser, _UsageError

if TYPE_CHECKING:
    from collections.abc import Callable


# The name of the program: the start of its usage, error and warning lines.
PROGRAM: Final = "stateset"


def _add_animations_parser(add_parser: Callable[..., _Parser]) -> None:
    animations = add_parser(
        "animations",
        allow_abbrev=False,
        help="turn the animations of the device off or on",
        description=(
            "Turn the animations of the device off or on, for example for steadier"
            " tests. stateset reads the three settings window_animation_scale,"
            " transition_animation_scale and animator_duration_scale, sends the"
            " change once with settings put global, and reads them again. When"
            " they are already the ones asked for, it sends no change. They stay"
            " until somebody changes them; after a change the text output names"
            " the command that puts them back. Exit 18 (state_failed) when the"
            " settings cannot be read before the change (nothing is changed then)"
            " or after it, or when they are not the ones asked for after it. Exit 0"
            " means that the settings read are the ones asked for, not that nothing"
            " moves: what an app moves in its own way, such as a video or a web"
            " page, goes on."
        ),
    )
    _add_common_options(animations, in_command=True)
    animations.add_argument(
        "value",
        metavar="VALUE",
        type=_animations,
        help=(
            "off, on (the normal length, 1.0) or three factors with commas between"
            " them, for windows, for the change from one screen to another and for"
            " the animations of apps, for example 1.0,0.5,1.0; each a plain"
            f" decimal number from 0 to {MAX_ANIMATION_SCALE}, at most 32 characters,"
            " with a digit on each side of a decimal point"
        ),
    )


def _animations(text: str) -> str:
    """Check ``VALUE`` of ``animations`` as it is read."""
    if _parse_animations(text) is None:
        shown = repr(text[:40]) + ("..." if len(text) > 40 else "")
        msg = f"VALUE needs {_FORM}, not {shown}"
        raise _UsageError(msg)
    return text


def _add_dark_mode_parser(add_parser: Callable[..., _Parser]) -> None:
    dark_mode = add_parser(
        "dark-mode",
        allow_abbrev=False,
        help="set the dark mode of the device",
        description=(
            "Set the dark mode of the device, from Android 10 on: on, off, auto"
            " (dark from sunset to sunrise), schedule (dark between the two times"
            " set on the device, from Android 11 on) or bedtime (dark during the"
            " device's bedtime, from Android 13 on). stateset reads the API level"
            " and the present value (cmd uimode night), sends the change once with"
            " the same command, and reads the value again. When it is already the"
            " one asked for, it sends no change. It stays until somebody changes"
            " it; after a change the text output names the command that puts it"
            " back. Exit 18 (state_failed) when this Android does not have the"
            " value or the present one cannot be read (nothing is changed then),"
            " or when the value cannot be read after the change, is not the one"
            " asked for, or comes from a device of another API level."
            " Exit 0 means that the value read is the one asked for,"
            " not that the screen is dark or light: an app can have no dark look,"
            " battery saver keeps the device dark, and with auto, schedule and"
            " bedtime Android can wait with the new look until the screen is off."
        ),
    )
    _add_common_options(dark_mode, in_command=True)
    dark_mode.add_argument(
        "mode",
        metavar="MODE",
        choices=DARK_MODES,
        help=f"one of {', '.join(DARK_MODES)}",
    )


def _add_font_size_parser(add_parser: Callable[..., _Parser]) -> None:
    font_size = add_parser(
        "font-size",
        allow_abbrev=False,
        help="set the font size of the device",
        description=(
            "Set the font size of the device as a factor to the normal size, 1.0."
            " stateset reads the setting font_scale, sends the change once with"
            " settings put system, and reads the setting again a second later,"
            " because Android writes it once more by itself. When it is already"
            " the one asked for, it sends no change. It stays until somebody"
            " changes it; after a change the text output names the command that"
            " puts it back. Android also saves the present list of languages in"
            " system_locales; the language stays. Exit 18 (state_failed) when the"
            " setting cannot be read before the change (nothing is changed then)"
            " or after it, or when it is not the one asked for after it. Exit 0"
            " means that the setting read is the one asked for, not that each text"
            " has that size: an app can choose its own, and from Android 14 on"
            " large text grows less than small text."
        ),
    )
    _add_common_options(font_size, in_command=True)
    font_size.add_argument(
        "size",
        metavar="SIZE",
        type=_font_size,
        help=(
            f"a plain decimal number from {MIN_FONT_SIZE} to {MAX_FONT_SIZE}, at"
            " most 32 characters, for example 2 or 1.15; 1.0 is the normal size"
        ),
    )


def _font_size(text: str) -> float:
    """Check ``SIZE`` of ``font-size`` as it is read."""
    size = _parse_font_size(text)
    if size is None:
        shown = repr(text[:40]) + ("..." if len(text) > 40 else "")
        msg = (
            f"SIZE needs a plain decimal number from {MIN_FONT_SIZE} to"
            f" {MAX_FONT_SIZE} (at most 32 characters), not {shown}"
        )
        raise _UsageError(msg)
    return size


def _add_launch_parser(add_parser: Callable[..., _Parser]) -> None:
    launch = add_parser(
        "launch",
        allow_abbrev=False,
        help="start an app and wait until it is in front",
        description=(
            "Start the app PACKAGE through its launcher activity (read with cmd"
            " package resolve-activity, started with am start -W --user current) and"
            " wait until it is the foreground app. With --restart the app is stopped"
            " first (am force-stop --user current); state it has not saved is lost."
            " Android decides which screen it then shows. The command starts the app"
            " on whatever device is selected. Exit 15 (launch_failed) when the"
            " launcher activity cannot be read (nothing is started then), the stop"
            " of --restart fails, am start does not report success, or the app is"
            " not in front within the timeout."
        ),
    )
    _add_common_options(launch, in_command=True)
    launch.add_argument("package", metavar="PACKAGE", help="the app's package name")
    launch.add_argument(
        "--restart",
        action="store_true",
        help="stop the app first; state it has not saved is lost",
    )
    launch.add_argument(
        "--timeout",
        metavar="SECONDS",
        help=(
            "how long the start may stay silent, then how long to wait for the"
            " app to come to the front (default 10)"
        ),
    )


def _add_rotation_parser(add_parser: Callable[..., _Parser]) -> None:
    rotation = add_parser(
        "rotation",
        allow_abbrev=False,
        help="set the rotation of the screen",
        description=(
            "Set the rotation of the screen: fix it at one of four positions, or"
            " let it follow how the device is held (auto). stateset reads the"
            " settings accelerometer_rotation and user_rotation and the display's"
            " size (wm size), sends the change once with settings put system, and"
            " reads the settings again. When the rotation is already the one asked"
            " for, it sends no change. The rotation stays until somebody changes"
            " it; after a change the text output names the command that puts it back."
            " Exit 18 (state_failed) when the settings or the size cannot be read"
            " before the change (nothing is changed then) or after it, or when"
            " the rotation or its settings are not the ones asked for after it,"
            " or the display is another one, as after folding a device."
            " Exit 0 means"
            " that the settings read are the ones asked for, not that the screen"
            " turned: an app can fix its own rotation. Folding or unfolding a"
            " device can change the settings again."
        ),
    )
    _add_common_options(rotation, in_command=True)
    rotation.add_argument(
        "rotation",
        metavar="ROTATION",
        choices=ROTATIONS,
        help=f"one of {', '.join(ROTATIONS)}",
    )


def _add_vibrate_parser(add_parser: Callable[..., _Parser]) -> None:
    vibrate = add_parser(
        "vibrate",
        allow_abbrev=False,
        help="make the device vibrate once, for example to find it",
        description=(
            "Make the selected device vibrate once, for example to find which"
            " phone it is. This is a device send of its own kind: it is not"
            " input to the screen, and it reaches the device whatever app is in"
            " front. stateset sends one shell request in which the device reads"
            " its API level (getprop ro.build.version.sdk, used only when getprop"
            " exits with 0 and its output ends in a line feed, and then kept as"
            " the text getprop printed, less that one line feed; the shell drops"
            " NUL bytes from it) and runs at most one"
            " vibrate command chosen by it, followed by echo uiprobe-exit:$?:"
            " cmd vibrator vibrate MS com.android.shell on API 26 to 30; cmd"
            " vibrator_manager synced -d uiprobe oneshot MS on API 31 and 32; cmd"
            " vibrator_manager synced -B -d uiprobe oneshot MS on API 33 to 999"
            " (-B: the command does not wait for the vibration to end). Below API"
            " 26, or when the level cannot be read as a number from 0 to 999"
            " written without leading zeros, it runs none (exit 14, input_failed,"
            " reason unsupported_api_level or api_level_unknown); nor does it on"
            " API 26 to 28 for more than 200 ms (reason duration_over_limit)."
            " A reply that does not report success (another exit status, other"
            " output, an empty line, a missing or cut marker line, a reply over"
            " 65536 characters) also exits with 14, and so does a reply cut by"
            " an orderly end of the connection, so exit 14 does not prove that"
            " the device completed the request; a connection error that adb"
            " reports exits with its own code instead, for example 10"
            " (adb_error). After such a reply or such an error the device may"
            " have vibrated. A reply over 64 MiB is refused first by adb's"
            " transport: exit 10 (adb_error). stateset never requests force"
            " (-f); the device's settings and policy, such as silent mode, Do"
            " Not Disturb or the vibration intensity, can suppress the"
            " vibration, so exit 0 does not prove that the device vibrated, and"
            " an emulator has no"
            " physical vibrator. The request is sent once and never resent."
        ),
    )
    _add_common_options(vibrate, in_command=True)
    vibrate.add_argument(
        "--ms",
        metavar="N",
        type=_vibrate_ms,
        help=(
            f"how long to vibrate in ms, 1 to {MAX_VIBRATE_MS}"
            f" (default {DEFAULT_VIBRATE_MS}); every repeated value is checked"
            " and the last one is used. API 26 to 28 accept at most 200 ms, so"
            " there the default is refused and --ms 200 or less must be given"
        ),
    )


def _vibrate_ms(text: str) -> int:
    """Check one ``--ms`` of ``vibrate`` as it is read: a plain decimal integer
    from 1 to 5000 (leading zeros allowed)."""
    digits = text.lstrip("0") if text.isascii() and text.isdigit() else None
    if digits is None or len(digits) > len(str(MAX_VIBRATE_MS)):
        number = 0
    else:
        number = int(digits or "0")
    if not 1 <= number <= MAX_VIBRATE_MS:
        shown = repr(text[:40]) + ("..." if len(text) > 40 else "")
        msg = f"--ms needs an integer from 1 to {MAX_VIBRATE_MS}, not {shown}"
        raise _UsageError(msg)
    return number


def _build_parser() -> _Parser:
    """Return the parser of the `stateset` program: ``animations``,
    ``dark-mode``, ``font-size``, ``launch``, ``rotation`` and ``vibrate``."""
    parser = _new_parser(PROGRAM, stateset.__version__)
    commands = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")
    _add_animations_parser(commands.add_parser)
    _add_dark_mode_parser(commands.add_parser)
    _add_font_size_parser(commands.add_parser)
    _add_launch_parser(commands.add_parser)
    _add_rotation_parser(commands.add_parser)
    _add_vibrate_parser(commands.add_parser)
    return parser
