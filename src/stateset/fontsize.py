"""`_FontSizeMixin`: the font size of the device, set through one setting.

Android keeps it in the system setting ``font_scale``: a factor, 1.0 when it was
never set. Read from Android's source (API 24 to 37): when the factor changes,
Android applies it and then writes it into ``font_scale`` once more by itself,
with the present list of languages into ``system_locales``. It keeps the factor
as a 32-bit float, and it refuses one outside 0.25 to 5.0.
"""

from __future__ import annotations

import re
from typing import Final, NamedTuple

from adbwire.errors import AdbwireError
from adbwire.failure import _EXIT_SUFFIX, _escaped
from stateset.change import (
    _ChangeMixin,
    _may_have_changed,
    _not_put_back,
    _sections,
    _StateChange,
    _succeeded,
)
from stateset.errors import StateFailedError

MIN_FONT_SIZE: Final = 0.25


MAX_FONT_SIZE: Final = 5.0


_KEY: Final = "font_scale"


_PUT: Final = f"settings put system {_KEY} "


_DELETE: Final = f"settings delete system {_KEY}"


_READ_COMMAND: Final = f"settings get system {_KEY}{_EXIT_SUFFIX}"


# Seconds to wait after a change. Android writes the setting once more by itself
# when it has applied the change, and that overwrites a change sent in between.
_SETTLE: Final = 1.0


_UNSET: Final = "null"


# What a font size without a setting is.
_DEFAULT: Final = 1.0


# A factor as the setting and the command line have it.
_NUMBER: Final = re.compile(r"[0-9]{1,3}(?:\.[0-9]{1,20})?")


class _Read(NamedTuple):
    """One read: the factor, and the text of the setting (None: not set)."""

    size: float
    text: str | None


def _same(one: float, other: float) -> bool:
    """Whether the two are the same within the precision of Android's 32-bit float:
    it can print the factor that was written with another last digit."""
    return abs(one - other) <= 2e-7 * max(one, other)


def _check_font_size(size: object) -> float:
    """Return `size` as a float when it is a number in the range."""
    if isinstance(size, bool) or not isinstance(size, (int, float)):
        msg = f"size must be an int or a float, not {type(size).__name__}"
        raise TypeError(msg)
    if not MIN_FONT_SIZE <= size <= MAX_FONT_SIZE:  # also for nan
        msg = f"size must be from {MIN_FONT_SIZE} to {MAX_FONT_SIZE}"
        raise ValueError(msg)
    return float(size)


def _parse_font_size(text: str) -> float | None:
    """Read a plain decimal number in the range; None when it is not one."""
    if not _NUMBER.fullmatch(text):
        return None
    size = float(text)
    return size if MIN_FONT_SIZE <= size <= MAX_FONT_SIZE else None


def _parse(reply: str) -> _Read | None:
    """Read the reply to `_READ_COMMAND`; None when any part of it is unclear."""
    sections = _sections(reply)
    if sections is None or len(sections) != 1 or len(sections[0]) != 1:
        return None
    text = sections[0][0]
    if text == _UNSET:
        return _Read(_DEFAULT, None)
    size = _parse_font_size(text)
    return None if size is None else _Read(size, text)


def _write(text: str | None) -> str:
    """The request that writes `text` into the setting; None deletes it."""
    return (_DELETE if text is None else _PUT + text) + _EXIT_SUFFIX


def _state_failed(
    reason: str,
    message: str,
    *,
    before: float | None = None,
    after: float | None = None,
    output: str = "",
) -> StateFailedError:
    """The failure for `reason`, with what was read; `output` is what the device
    printed, when that was not what it should be."""
    details: dict[str, object] = {"state": "font-size", "reason": reason}
    found = {"before": before, "after": after}
    details.update({name: v for name, v in found.items() if v is not None})
    shown = _escaped(output.strip())
    if shown:
        details["output"] = shown
    return StateFailedError(message, details=details)


def _first(before: _Read) -> tuple[str, dict[str, object], str]:
    """The state, its details and its words for an error that has others."""
    details: dict[str, object] = {"state": "font-size", "before": before.size}
    return "the font size", details, str(before.size)


class FontSizeChange(_StateChange[float]):
    """What `Device.set_font_size` did; with ``with`` it puts the old one back.

    Attributes:
        before: The font size before; 1.0 when it was not set.
        after: The font size now: the one asked for.
        changed: Whether a change was sent; False when `before` was already the
            font size asked for.

    At the end of a ``with`` block the setting is written back as it was, once,
    also when the block raised, and deleted again when it was not set. It is left
    alone when nothing had been changed, and when it is no longer the one that
    `Device.set_font_size` left: then `StateFailedError` (``changed_meanwhile``)
    says what it is now. It is read right before it is written; a change by
    somebody else between the two is overwritten, as Android has no request that
    does both.

    When the block raised, its own error goes on, and an error of the putting
    back is added to it as a note, when its class takes one. Only a
    `KeyboardInterrupt` (or another exception that is no `Exception`) during the
    putting back comes first.
    """

    _name = "the font size"


class _FontSizeMixin(_ChangeMixin):
    """Setting the font size of the device."""

    # How the commands this mixin sends that change the device start (see
    # `adbwire.pin._PinMixin`).
    _CHANGING_PREFIXES = (_PUT, _DELETE)

    def set_font_size(self, size: float) -> FontSizeChange:
        """Set the font size of the device and check the setting.

        `size` is the factor to the normal size, from `MIN_FONT_SIZE` (0.25) to
        `MAX_FONT_SIZE` (5.0), the range that Android takes; 1.0 is the normal
        size. Android keeps about seven digits, so two sizes that differ only
        beyond them count as the same.

        It stays so until somebody changes it. With ``with`` the setting is put
        back at the end (see `FontSizeChange`)::

            with device.set_font_size(1.3):
                ...

        1. ``font_scale`` is read. When it cannot be read, nothing is sent that
           changes the device. Not set counts as 1.0.
        2. When the font size is already the one asked for, nothing more is sent.
        3. The change, ``settings put system font_scale``, is sent once and never
           resent.
        4. A second later it is read again and has to be the one asked for.
           Android writes the setting once more by itself after a change, which
           would overwrite a change sent next.

        This checks the setting, not the screen: an app can choose its own text
        sizes, and from Android 14 on large text grows less than small text. An
        app that is open can build its screen anew. Android also saves the
        present list of languages in ``system_locales``; the language stays.

        Raises:
            TypeError: `size` is not an int or a float.
            ValueError: `size` is not from 0.25 to 5.0.
            StateFailedError: The font size could not be read before
                (``unreadable_before``, no change sent) or after the change
                (``unreadable_after``), or it is not the one asked for after it
                (``not_changed``).
            AdbError: The adb protocol or a command failed. When it came
                while or after the change was sent, the message says that the
                font size may have changed, and ``details`` hold
                ``may_have_changed`` True. This holds for the errors below too.
            AdbServerUnavailableError: The adb server cannot be reached.
            DeviceNotFoundError: The device is gone, or (pinned) it has to be
                proven again first.
            DeviceOfflineError: The device is offline.
            DeviceUnauthorizedError: The device has not authorized this host.

        The first two are raised before the adb server is contacted.
        """
        wanted = _check_font_size(size)
        before = self._read_font_size_before()
        if _same(before.size, wanted):
            return FontSizeChange(before.size, before.size, None)
        self._change_font_size(before, _Read(wanted, str(round(wanted, 9))))

        def restore() -> None:
            self._restore_font_size(before, wanted)

        return FontSizeChange(before.size, wanted, restore)

    def _font_size_reply(self) -> str:
        """Send the read."""
        return self._shell_text(_READ_COMMAND, read_only=True)

    def _read_font_size_before(self) -> _Read:
        """Read the font size; nothing is changed when that fails."""
        reply = self._font_size_reply()
        read = _parse(reply)
        if read is None:
            msg = "the font size could not be read; nothing was changed"
            raise _state_failed("unreadable_before", msg, output=reply)
        return read

    def _change_font_size(
        self, first: _Read, wanted: _Read, *, back: bool = False
    ) -> None:
        """Write `wanted` once and check it. `first` is the font size at first;
        `back` says that the command puts it back."""
        name = "the change back" if back else "the change"
        sent: list[str] = []
        try:
            answer = self._send_change(_write(wanted.text), sent)
            if not _succeeded(answer):
                self._doubt(StateFailedError("the change did not report success"))
            self._sleep(_SETTLE)
            reply = self._font_size_reply()
        except AdbwireError as error:
            if sent:
                raise _may_have_changed(error, *_first(first), back=back) from error
            if back:
                raise _not_put_back(error, *_first(first)) from error
            raise
        after = _parse(reply)
        if after is None:
            msg = (
                f"{name} was sent, but the font size could not be read after it;"
                f" at first it was {first.size}"
            )
            raise _state_failed(
                "unreadable_after", msg, before=first.size, output=reply
            )
        if not _same(after.size, wanted.size):
            msg = (
                f"{name} was sent, but the font size is not the one asked for:"
                f" now {after.size}, at first it was {first.size}"
            )
            raise _state_failed(
                "not_changed",
                msg,
                before=first.size,
                after=after.size,
                output="" if _succeeded(answer) else answer,
            )

    def _restore_font_size(self, first: _Read, left: float) -> None:
        """Write the setting of `first` back, if the font size is still the one
        that `set_font_size` `left`."""
        try:
            now = self._read_font_size_before()
        except AdbwireError as error:
            raise _not_put_back(error, *_first(first)) from error
        if not _same(now.size, left):
            msg = (
                "the font size was changed meanwhile and is left as it is:"
                f" now {now.size}, at first it was {first.size}"
            )
            raise _state_failed(
                "changed_meanwhile", msg, before=first.size, after=now.size
            )
        self._change_font_size(first, first, back=True)
