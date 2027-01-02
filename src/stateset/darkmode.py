"""`_DarkModeMixin`: the dark mode of the device, set with ``cmd uimode night``.

Android has this command with a public dark mode from Android 10 (API 29) on.
Read from Android's source, versions 9 to 17: without a value it prints ``Night
mode: `` and the present one; with a value it sets that one and prints what
holds then. It ends with 0 also when the device refused the change, so the value
has to be read again. ``on`` and ``off`` take effect at once. The other three
follow a clock; while the screen is on, Android can wait with their effect until
it is off. Tried on emulators at API 36 and 37; at API 24 the command does not
exist.
"""

from __future__ import annotations

import re

# Imported at run time, not only for type checking, so that
# typing.get_type_hints() resolves the annotations of the public API.
from typing import Final, NamedTuple

from adbwire.errors import AdbwireError
from adbwire.failure import _EXIT_SUFFIX, _escaped, _lines
from stateset.change import (
    _DONE,
    _ChangeMixin,
    _may_have_changed,
    _not_put_back,
    _sections,
    _StateChange,
    _succeeded,
)
from stateset.errors import StateFailedError

# Every value of `Device.set_dark_mode` and of ``stateset dark-mode``, and the
# first API level that has it.
_FIRST_API: Final = {"on": 29, "off": 29, "auto": 29, "schedule": 30, "bedtime": 33}


DARK_MODES: Final = tuple(_FIRST_API)


_ANDROID: Final = {29: "10", 30: "11", 33: "13"}


_NIGHT: Final = "cmd uimode night"


# The one read: the API level, which decides the words, and the present value.
_READ_COMMAND: Final = (
    f"getprop ro.build.version.sdk{_EXIT_SUFFIX}; {_NIGHT}{_EXIT_SUFFIX}"
)


_API_LINE: Final = re.compile(r"[1-9][0-9]{0,2}")


_ANSWER: Final = "Night mode: "


class _Read(NamedTuple):
    """One read: the API level, and the value as `Device.set_dark_mode` takes it."""

    api_level: int
    word: str


def _check_dark_mode(mode: object) -> str:
    """Return `mode` as a plain str when it is one of `DARK_MODES`."""
    if not isinstance(mode, str):
        msg = f"mode must be a str, not {type(mode).__name__}"
        raise TypeError(msg)
    word = str.__str__(mode)
    if word not in DARK_MODES:
        shown = ascii(word[:40]) + ("..." if len(word) > 40 else "")
        msg = f"mode must be one of {', '.join(DARK_MODES)}, not {shown}"
        raise ValueError(msg)
    return word


def _android_words(api_level: int) -> dict[str, str]:
    """What Android calls each value that `api_level` has."""
    words = {
        "on": "yes",
        "off": "no",
        "auto": "auto",
        "schedule": "custom" if api_level < 33 else "custom_schedule",
        "bedtime": "custom_bedtime",
    }
    return {w: a for w, a in words.items() if api_level >= _FIRST_API[w]}


def _api_level(text: str) -> int | None:
    """The API level at the start of a reply to `_READ_COMMAND`, or None."""
    lines = _lines(text)
    if len(lines) < 3 or lines[1] != _DONE or not _API_LINE.fullmatch(lines[0]):
        return None
    return int(lines[0])


def _parse(text: str) -> _Read | None:
    """Read the reply to `_READ_COMMAND`; None when any part of it is unclear."""
    api_level, sections = _api_level(text), _sections(text)
    if api_level is None or sections is None or len(sections) != 2:
        return None
    for word, android in _android_words(api_level).items():
        if sections[1] == [_ANSWER + android]:
            return _Read(api_level, word)
    return None


def _set_command(read: _Read, word: str) -> str:
    """The request that sets `word` on the device of `read`."""
    return f"{_NIGHT} {_android_words(read.api_level)[word]}{_EXIT_SUFFIX}"


def _state_failed(
    reason: str,
    message: str,
    *,
    before: str | None = None,
    after: str | None = None,
    api_level: int | None = None,
    output: str = "",
) -> StateFailedError:
    """The failure for `reason`, with what was read; `output` is what the device
    printed, when that was not what it should be."""
    details: dict[str, object] = {"state": "dark-mode", "reason": reason}
    found = {"before": before, "after": after, "api_level": api_level}
    details.update({name: v for name, v in found.items() if v is not None})
    shown = _escaped(output.strip())
    if shown:
        details["output"] = shown
    return StateFailedError(message, details=details)


def _unsupported(what: str, first: int, api_level: int) -> StateFailedError:
    """The failure for a device whose Android does not have `what`."""
    msg = (
        f"{what} needs Android {_ANDROID[first]} (API {first}) or newer, and this"
        f" device has API {api_level}; nothing was changed"
    )
    return _state_failed("unsupported", msg, api_level=api_level)


def _first(before: str) -> tuple[str, dict[str, object], str]:
    """The state, its details and its word for an error that has others."""
    return "the dark mode", {"state": "dark-mode", "before": before}, before


def _another_device(first: _Read, now: _Read) -> str:
    """What is said when `now` was read from a device of another API level."""
    return (
        f"another device answers under this serial: its API level is {now.api_level}"
        f" and its dark mode {now.word}, at first they were {first.api_level} and"
        f" {first.word}"
    )


def _other_device(
    reason: str, message: str, first: _Read, now: _Read
) -> StateFailedError:
    """The failure for a read `now` from a device of another API level."""
    error = _state_failed(reason, message, before=first.word, after=now.word)
    levels = {"before_api_level": first.api_level, "after_api_level": now.api_level}
    return StateFailedError(error.message, details={**error.details, **levels})


class DarkModeChange(_StateChange[str]):
    """What `Device.set_dark_mode` did; with ``with`` it puts the old one back.

    Attributes:
        before: The dark mode before, one of `DARK_MODES`.
        after: The dark mode now: the one asked for.
        changed: Whether a change was sent; False when `before` was already the
            dark mode asked for.

    At the end of a ``with`` block the old one is set again, once, also when the
    block raised. It is left alone when nothing had been changed, and when the one
    read then is no longer the one that `Device.set_dark_mode` left or comes from a
    device of another API level, as after another emulator took the serial: then
    `StateFailedError` (``changed_meanwhile``) says what it is now. It is read
    right before it is set; a change by somebody else between the two is
    overwritten, as Android has no request that does both.

    When the block raised, its own error goes on, and an error of the putting
    back is added to it as a note, when its class takes one. Only a
    `KeyboardInterrupt` (or another exception that is no `Exception`) during the
    putting back comes first.
    """

    _name = "the dark mode"


class _DarkModeMixin(_ChangeMixin):
    """Setting the dark mode of the device."""

    # How the command this mixin sends that changes the device starts (see
    # `adbwire.pin._PinMixin`).
    _CHANGING_PREFIXES = (_NIGHT + " ",)

    def set_dark_mode(self, mode: str) -> DarkModeChange:
        """Set the dark mode of the device and check it.

        `mode` is one of `DARK_MODES`: ``on`` and ``off``, ``auto`` (dark from
        sunset to sunrise), ``schedule`` (dark between the two times set on the
        device; from Android 11 on) and ``bedtime`` (dark during the device's
        bedtime; from Android 13 on). The times themselves are not changed.

        It stays so until somebody changes it. With ``with`` the old one is set
        again at the end (see `DarkModeChange`)::

            with device.set_dark_mode("on"):
                ...

        1. The API level and the present dark mode are read in one request
           (``getprop ro.build.version.sdk`` and ``cmd uimode night``). When one
           of them cannot be read, or this Android does not have `mode`, nothing
           is sent that changes the device.
        2. When the dark mode is already the one asked for, nothing more is sent.
        3. The change, ``cmd uimode night`` with Android's word for `mode`, is
           sent once and never resent.
        4. Both are read again. The dark mode has to be the one asked for, and the
           API level the same as before.

        This checks the setting, not the screen: an app without a dark look
        stays light, and battery saver keeps the device dark. ``auto``,
        ``schedule`` and ``bedtime`` can wait with the new look until the
        screen is off.

        Raises:
            TypeError: `mode` is not a str.
            ValueError: `mode` is not one of `DARK_MODES`.
            StateFailedError: This Android does not have `mode`
                (``unsupported``, no change sent), the dark mode could not be
                read before (``unreadable_before``, no change sent) or after the
                change (``unreadable_after``), or the read after the change
                shows another one than asked for or another API level
                (``not_changed``).
            AdbError: The adb protocol or a command failed. When it came
                while or after the change was sent, the message says that the
                dark mode may have changed, and ``details`` hold
                ``may_have_changed`` True. This holds for the errors below too.
            AdbServerUnavailableError: The adb server cannot be reached.
            DeviceNotFoundError: The device is gone, or (pinned) it has to be
                proven again first.
            DeviceOfflineError: The device is offline.
            DeviceUnauthorizedError: The device has not authorized this host.

        The first two are raised before the adb server is contacted.
        """
        word = _check_dark_mode(mode)
        reply = self._dark_mode_reply()
        api_level = _api_level(reply)
        if api_level is not None and api_level < _FIRST_API[word]:
            lowest = min(_FIRST_API.values())
            what = "the dark mode" if api_level < lowest else f"the dark mode {word}"
            first = lowest if api_level < lowest else _FIRST_API[word]
            raise _unsupported(what, first, api_level)
        before = self._dark_mode_before(reply)
        if before.word == word:
            return DarkModeChange(word, word, None)
        self._change_dark_mode(before, word)

        def restore() -> None:
            self._restore_dark_mode(before, word)

        return DarkModeChange(before.word, word, restore)

    def _dark_mode_reply(self) -> str:
        """Send the read."""
        return self._shell_text(_READ_COMMAND, read_only=True)

    def _dark_mode_before(self, reply: str) -> _Read:
        """Read `reply`; nothing is changed when that fails."""
        read = _parse(reply)
        if read is None:
            msg = "the dark mode could not be read; nothing was changed"
            raise _state_failed("unreadable_before", msg, output=reply)
        return read

    def _change_dark_mode(self, first: _Read, word: str, *, back: bool = False) -> None:
        """Set `word` once and check it. `first` is the dark mode at first; `back`
        says that the command puts it back."""
        name = "the change back" if back else "the change"
        sent: list[str] = []
        try:
            answer = self._send_change(_set_command(first, word), sent)
            if not _succeeded(answer):
                self._doubt(StateFailedError("the change did not report success"))
            reply = self._dark_mode_reply()
        except AdbwireError as error:
            state = _first(first.word)
            if sent:
                raise _may_have_changed(error, *state, back=back) from error
            if back:
                raise _not_put_back(error, *state) from error
            raise
        after = _parse(reply)
        if after is None:
            msg = (
                f"{name} was sent, but the dark mode could not be read after it;"
                f" at first it was {first.word}"
            )
            raise _state_failed(
                "unreadable_after", msg, before=first.word, output=reply
            )
        if after.api_level != first.api_level:
            msg = f"{name} was sent, but {_another_device(first, after)}"
            raise _other_device("not_changed", msg, first, after)
        if after.word != word:
            msg = (
                f"{name} was sent, but the dark mode is not the one asked for:"
                f" now {after.word}, at first it was {first.word}"
            )
            raise _state_failed(
                "not_changed",
                msg,
                before=first.word,
                after=after.word,
                output="" if _succeeded(answer) else answer,
            )

    def _restore_dark_mode(self, first: _Read, left: str) -> None:
        """Set the dark mode of `first` again, if it is still the one that
        `set_dark_mode` `left`, on a device of the same API level."""
        try:
            now = self._dark_mode_before(self._dark_mode_reply())
        except AdbwireError as error:
            raise _not_put_back(error, *_first(first.word)) from error
        if now.api_level != first.api_level:
            msg = f"the dark mode was not put back: {_another_device(first, now)}"
            raise _other_device("changed_meanwhile", msg, first, now)
        if now.word != left:
            msg = (
                "the dark mode was changed meanwhile and is left as it is:"
                f" now {now.word}, at first it was {first.word}"
            )
            raise _state_failed(
                "changed_meanwhile", msg, before=first.word, after=now.word
            )
        self._change_dark_mode(first, first.word, back=True)
