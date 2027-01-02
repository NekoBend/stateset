"""`_FontSizeMixin`: the font size of the device, set through one setting.

Android keeps it in the system setting ``font_scale``: a factor, 1.0 when it was
never set. Read from Android's source (API 24 to 37): when the factor changes,
Android applies it and then writes it into ``font_scale`` once more by itself,
with the present list of languages into ``system_locales``. It keeps the factor
as a 32-bit float, and API 36 and 37 refuse one outside 0.25 to 5.0;
API 24 takes it.
"""

from __future__ import annotations

import re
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


# What ``settings delete`` prints for a setting that was there (seen at API 24, 36
# and 37).
_DELETED: Final = "Deleted 1 rows"


# A size as the setting and the command line have it, with at most 32 characters.
_NUMBER: Final = re.compile(r"(?=.{1,32}\Z)([0-9]+)(?:\.([0-9]+))?")


class _Read(NamedTuple):
    """One read: the font size, and the text of the setting (None: not set)."""

    size: float
    text: str | None

    def shown(self) -> dict[str, float | None]:
        """Return the setting by its Android name."""
        return {_KEY: None if self.text is None else self.size}

    def described(self) -> str:
        """The font size, for a message."""
        return f"{self.size} (not set)" if self.text is None else str(self.size)


def _float32(top: int, bottom: int) -> float:
    """Round ``top / bottom``, a size in the range, to a 32-bit float, as Android
    keeps it: to the nearest one, and between two to the even one.

    With whole numbers, as rounding to Python's float first can lead to another one.
    """
    bits = 25  # the floats from 0.25 to 0.5 are 2**-25 apart
    while top * 2**bits >= bottom * 2**24:
        bits -= 1
    steps, rest = divmod(top * 2**bits, bottom)
    if 2 * rest > bottom or (2 * rest == bottom and steps % 2):
        steps += 1
    return steps / 2**bits


def _shortest(kept: float) -> float:
    """The number with the fewest digits that is the same 32-bit float as `kept`.

    Two sizes are the same for Android exactly when these are equal.
    """
    shorter = (float(f"{kept:.{digits}g}") for digits in range(1, 10))
    return next(
        n for n in shorter if _in_range(n) and _float32(*n.as_integer_ratio()) == kept
    )


def _in_range(size: float) -> bool:
    return MIN_FONT_SIZE <= size <= MAX_FONT_SIZE


def _check_font_size(size: object) -> float:
    """Return `size` as Android keeps it when it is a number in the range."""
    if isinstance(size, bool) or not isinstance(size, (int, float)):
        msg = f"size must be an int or a float, not {type(size).__name__}"
        raise TypeError(msg)
    # Through the base type's own method, so that a subclass cannot change the value.
    try:
        is_int = isinstance(size, int)
        value = int.__float__(size) if is_int else float.__float__(size)
    except OverflowError:
        value = float("inf")
    if not _in_range(value):  # also for nan
        msg = f"size must be from {MIN_FONT_SIZE} to {MAX_FONT_SIZE}, not {value!r}"
        raise ValueError(msg)
    return _shortest(_float32(*value.as_integer_ratio()))


def _parse_font_size(text: str) -> float | None:
    """Read a plain decimal number; None when it is not one in the range.

    The range is checked on the exact decimal value, so a number just outside of
    it is refused even when it rounds to its end.
    """
    match = _NUMBER.fullmatch(text)
    if match is None:
        return None
    whole, fraction = int(match[1]), (match[2] or "").rstrip("0")
    too_small = whole == 0 and fraction < "25"
    if too_small or whole > 5 or (whole == 5 and fraction):
        return None
    digits = match[2] or ""
    kept = _float32(int(match[1] + digits), 10 ** len(digits))
    return _shortest(kept)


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


def _is_written(now: _Read, wanted: _Read, answer: str) -> bool:
    """Whether `now` is `wanted` after it was written with this `answer`.

    Android can write 1.0 into a deleted setting by itself. That counts only when
    the device says that it deleted the setting: otherwise the 1.0 can be one that
    somebody else wrote.
    """
    if wanted.text is not None or now.text is None:
        return (now.size, now.text is None) == (wanted.size, wanted.text is None)
    deleted = _succeeded(answer) and _DELETED in _lines(answer)
    return now.size == _DEFAULT and deleted


def _fault(now: _Read, wanted: _Read) -> str:
    """Why `now` is not `wanted`, for a message (see `_is_written`)."""
    if wanted.text is not None and now.text is None:
        return "the setting is not there"
    if wanted.text is None and now.size == _DEFAULT:
        return "the deletion was not confirmed"
    return "the font size is not the one asked for"


def _state_failed(
    reason: str,
    message: str,
    *,
    before: _Read | None = None,
    after: _Read | None = None,
    output: str = "",
) -> StateFailedError:
    """The failure for `reason`, with what was read; `output` is what the device
    printed, when that was not what it should be."""
    details: dict[str, object] = {"state": "font-size", "reason": reason}
    for name, read in (("before", before), ("after", after)):
        if read is not None:
            details[name] = read.size
            details[f"{name}_settings"] = read.shown()
    shown = _escaped(output.strip())
    if shown:
        details["output"] = shown
    return StateFailedError(message, details=details)


def _first(before: _Read) -> tuple[str, dict[str, object], str]:
    """The state, its details and its words for an error that has others."""
    details: dict[str, object] = {"state": "font-size", "before": before.size}
    details["before_settings"] = before.shown()
    return "the font size", details, before.described()


class FontSizeChange(_StateChange[float]):
    """What `Device.set_font_size` did; with ``with`` it puts the old one back.

    Attributes:
        before: The font size before; 1.0 when it was not set.
        after: The font size now: the one asked for, as Android keeps it (a 32-bit
            float, here with the fewest digits that name it).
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
        `MAX_FONT_SIZE` (5.0), the range that newer Android versions take; 1.0
        is the normal size. Android keeps it as a 32-bit float, about seven
        digits: two sizes that are the same one count as the same.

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
                or the setting is gone (``not_changed``).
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
        if before.size == wanted:
            return FontSizeChange(before.size, before.size, None)
        self._change_font_size(before, _Read(wanted, str(wanted)))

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
                f" at first it was {first.described()}"
            )
            raise _state_failed("unreadable_after", msg, before=first, output=reply)
        if not _is_written(after, wanted, answer):
            msg = (
                f"{name} was sent, but {_fault(after, wanted)}:"
                f" now {after.described()}, at first it was {first.described()}"
            )
            raise _state_failed(
                "not_changed",
                msg,
                before=first,
                after=after,
                output="" if answer.strip() == _DONE else answer,
            )

    def _restore_font_size(self, first: _Read, left: float) -> None:
        """Write the setting of `first` back, if the font size is still the one
        that `set_font_size` `left`."""
        try:
            now = self._read_font_size_before()
        except AdbwireError as error:
            raise _not_put_back(error, *_first(first)) from error
        if now.text is None or now.size != left:
            msg = (
                "the font size was changed meanwhile and is left as it is:"
                f" now {now.described()}, at first it was {first.described()}"
            )
            raise _state_failed("changed_meanwhile", msg, before=first, after=now)
        self._change_font_size(first, first, back=True)
