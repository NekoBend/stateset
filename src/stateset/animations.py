"""`_AnimationsMixin`: the animations of the device, set through three settings.

Android keeps a factor for the length of its animations in three global settings:
``window_animation_scale`` (a window opens or closes),
``transition_animation_scale`` (one screen follows another) and
``animator_duration_scale`` (the animations that an app makes with Android's
animators). 0 turns them off and 1 is the normal length. Tried on emulators at API
24, 36 and 37: a device can come without some of the settings, which is the normal
length too. But when a setting is deleted, Android goes on with the factor that it
had (API 24 and 36), so a setting that was not there is put back as 1.0.
"""

from __future__ import annotations

import re
from typing import Final, NamedTuple

from adbwire.errors import AdbwireError
from adbwire.failure import _EXIT_SUFFIX, _escaped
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

# In the order in which a value names their factors.
_KEYS: Final = (
    "window_animation_scale",
    "transition_animation_scale",
    "animator_duration_scale",
)


MAX_ANIMATION_SCALE: Final = 10


_PUT: Final = "settings put global "


# The one read: the three settings, each with its exit status.
_READ_COMMAND: Final = "; ".join(
    f"settings get global {key}{_EXIT_SUFFIX}" for key in _KEYS
)


_UNSET: Final = "null"


# What a setting that is not there counts as.
_NORMAL: Final = "1.0"


_WORDS: Final = {"off": ("0.0",) * 3, "on": (_NORMAL,) * 3}


# A factor as a setting and the command line have it, with at most 32 characters.
_NUMBER: Final = re.compile(r"(?=.{1,32}\Z)([0-9]+)(?:\.([0-9]+))?")


# A carriage return and a line feed, together or alone.
_LINE_END: Final = re.compile(r"\r\n|\r|\n")


# What a value has to be, for a message.
_FORM: Final = (
    "on, off or three plain decimal numbers from 0 to"
    f" {MAX_ANIMATION_SCALE} (each at most 32 characters) with commas between them,"
    " such as 1.0,0.5,1.0"
)


class _Scales(NamedTuple):
    """The texts of the three settings; None for one that is not set."""

    window: str | None
    transition: str | None
    animator: str | None

    @property
    def factors(self) -> tuple[str, ...]:
        """The three factors, each written in one way only."""
        return tuple(_NORMAL if t is None else _factor(t) or t for t in self)

    @property
    def word(self) -> str:
        """The value as `Device.set_animations` takes it."""
        factors = self.factors
        for word, those in _WORDS.items():
            if factors == those:
                return word
        return ",".join(factors)

    def shown(self) -> dict[str, str | None]:
        """Return the three settings by their Android names."""
        return dict(zip(_KEYS, self, strict=True))

    def described(self) -> str:
        """The value and the settings, for a message."""
        settings = ", ".join(
            f"{key} {_UNSET if text is None else text}"
            for key, text in self.shown().items()
        )
        return f"{self.word} ({settings})"


def _factor(text: str) -> str | None:
    """Write a plain decimal number in the range in one way: with no needless zero
    and with at least one digit behind the point. None when it is not one."""
    match = _NUMBER.fullmatch(text)
    if match is None:
        return None
    whole, fraction = int(match[1]), (match[2] or "").rstrip("0")
    if whole > MAX_ANIMATION_SCALE or (whole == MAX_ANIMATION_SCALE and fraction):
        return None
    return f"{whole}.{fraction or '0'}"


def _parse_animations(text: str) -> _Scales | None:
    """Read a value of `Device.set_animations`; None when it is not one."""
    factors = _WORDS.get(text) or tuple(_factor(part) for part in text.split(","))
    if len(factors) != len(_KEYS) or None in factors:
        return None
    return _Scales(*factors)


def _check_animations(animations: object) -> _Scales:
    """Return the three factors that `animations` stands for."""
    if not isinstance(animations, str):
        msg = f"animations must be a str, not {type(animations).__name__}"
        raise TypeError(msg)
    text = str.__str__(animations)
    wanted = _parse_animations(text)
    if wanted is None:
        shown = ascii(text[:40]) + ("..." if len(text) > 40 else "")
        msg = f"animations must be {_FORM}, not {shown}"
        raise ValueError(msg)
    return wanted


def _parse(reply: str) -> _Scales | None:
    """Read the reply to `_READ_COMMAND`; None when any part of it is unclear, also
    when a setting holds a carriage return: it would be lost at the end of a line."""
    if "\r" in reply and set(_LINE_END.findall(reply)) != {"\r\n"}:
        return None
    sections = _sections(reply)
    if sections is None or [len(lines) for lines in sections] != [1] * len(_KEYS):
        return None
    texts = [None if text == _UNSET else text for (text,) in sections]
    if any(text is not None and _factor(text) is None for text in texts):
        return None
    return _Scales(*texts)


def _write(scales: _Scales) -> str:
    """The one request that writes the three settings."""
    commands = (f"{_PUT}{key} {text}" for key, text in scales.shown().items())
    return " && ".join(commands) + _EXIT_SUFFIX


def _state_failed(
    reason: str,
    message: str,
    *,
    before: _Scales | None = None,
    after: _Scales | None = None,
    output: str = "",
) -> StateFailedError:
    """The failure for `reason`, with what was read; `output` is what the device
    printed, when that was not what it should be."""
    details: dict[str, object] = {"state": "animations", "reason": reason}
    for name, read in (("before", before), ("after", after)):
        if read is not None:
            details[name] = read.word
            details[f"{name}_settings"] = read.shown()
    shown = _escaped(output.strip())
    if shown:
        details["output"] = shown
    return StateFailedError(message, details=details)


def _first(before: _Scales) -> tuple[str, dict[str, object], str]:
    """The state, its details and its words for an error that has others."""
    details: dict[str, object] = {"state": "animations", "before": before.word}
    details["before_settings"] = before.shown()
    return "the setting of the animations", details, before.described()


class AnimationsChange(_StateChange[str]):
    """What `Device.set_animations` did; with ``with`` it puts the old one back.

    Attributes:
        before: The value before: ``"on"``, ``"off"`` or the three factors, such
            as ``"1.0,0.5,1.0"``. A setting that was not there counts as 1.0.
        after: The value now: the one asked for, in the same form.
        changed: Whether a change was sent; False when `before` was already the
            value asked for.

    At the end of a ``with`` block the three settings are written back as they were,
    once, also when the block raised; one that was not set becomes 1.0, as Android would
    go on with the last factor when it is deleted. They are left alone when nothing had
    been changed, and when one of them is no longer what `Device.set_animations` left:
    then `StateFailedError` (``changed_meanwhile``) says what they are now. They are
    read right before they are written; a change by somebody else between the two is
    overwritten, as Android has no request that does both.

    When the block raised, its own error goes on, and an error of the putting
    back is added to it as a note, when its class takes one. Only a
    `KeyboardInterrupt` (or another exception that is no `Exception`) during the
    putting back comes first.
    """

    _name = "the setting of the animations"


class _AnimationsMixin(_ChangeMixin):
    """Turning the animations of the device off and on."""

    # How the commands this mixin sends that change the device start (see
    # `adbwire.pin._PinMixin`).
    _CHANGING_PREFIXES = (_PUT,)

    def set_animations(self, animations: str) -> AnimationsChange:
        """Turn the animations of the device off or on and check the settings.

        `animations` is ``"off"`` (the three settings 0), ``"on"`` (all 1.0, the
        normal length) or three factors with commas between them: for windows, for
        the change from one screen to another and for the animations of apps.
        ``"1.0,0.5,1.0"`` makes the second half as long. Each is a plain decimal
        number from 0 to `MAX_ANIMATION_SCALE`.

        It stays so until somebody changes it. With ``with`` the settings are put
        back at the end (see `AnimationsChange`)::

            with device.set_animations("off"):
                ...

        1. ``window_animation_scale``, ``transition_animation_scale`` and
           ``animator_duration_scale`` are read in one request. When one of them
           cannot be read, nothing is sent that changes the device. Not set counts
           as 1.0.
        2. When all three are already the ones asked for, nothing more is sent.
        3. The three are written in one request (``settings put global``), once,
           and never resent.
        4. They are read again and have to be the ones asked for.

        This checks the settings, not the screen: what an app moves in its own
        way, such as a video, a game or a web page, goes on.

        Raises:
            TypeError: `animations` is not a str.
            ValueError: `animations` is none of these values.
            StateFailedError: The settings could not be read before
                (``unreadable_before``, no change sent) or after the change
                (``unreadable_after``), or are not the ones asked for after it
                (``not_changed``).
            AdbError: The adb protocol or a command failed. When it came
                while or after the change was sent, the message says that the
                setting may have changed, and ``details`` hold
                ``may_have_changed`` True. This holds for the errors below too.
            AdbServerUnavailableError: The adb server cannot be reached.
            DeviceNotFoundError: The device is gone, or (pinned) it has to be
                proven again first.
            DeviceOfflineError: The device is offline.
            DeviceUnauthorizedError: The device has not authorized this host.

        The first two are raised before the adb server is contacted.
        """
        wanted = _check_animations(animations)
        before = self._read_animations_before()
        if before.factors == wanted.factors:
            return AnimationsChange(before.word, before.word, None)
        self._change_animations(before, wanted)

        def restore() -> None:
            self._restore_animations(before, wanted)

        return AnimationsChange(before.word, wanted.word, restore)

    def _animations_reply(self) -> str:
        """Send the read."""
        return self._shell_text(_READ_COMMAND, read_only=True)

    def _read_animations_before(self) -> _Scales:
        """Read the three settings; nothing is changed when that fails."""
        reply = self._animations_reply()
        read = _parse(reply)
        if read is None:
            msg = (
                "the settings of the animations could not be read; nothing was changed"
            )
            raise _state_failed("unreadable_before", msg, output=reply)
        return read

    def _change_animations(
        self, first: _Scales, wanted: _Scales, *, back: bool = False
    ) -> None:
        """Write `wanted` once and check it. `first` are the settings at first;
        `back` says that the command puts them back."""
        name = "the change back" if back else "the change"
        sent: list[str] = []
        try:
            answer = self._send_change(_write(wanted), sent)
            if not _succeeded(answer):
                self._doubt(StateFailedError("the change did not report success"))
            reply = self._animations_reply()
        except AdbwireError as error:
            if sent:
                raise _may_have_changed(error, *_first(first), back=back) from error
            if back:
                raise _not_put_back(error, *_first(first)) from error
            raise
        after = _parse(reply)
        if after is None:
            msg = (
                f"{name} was sent, but the settings of the animations could not be"
                f" read after it; at first it was {first.described()}"
            )
            raise _state_failed("unreadable_after", msg, before=first, output=reply)
        if after != wanted:
            msg = (
                f"{name} was sent, but the settings of the animations are not the"
                f" ones asked for: now {after.described()}, at first it was"
                f" {first.described()}"
            )
            raise _state_failed(
                "not_changed",
                msg,
                before=first,
                after=after,
                output="" if answer.strip() == _DONE else answer,
            )

    def _restore_animations(self, first: _Scales, left: _Scales) -> None:
        """Write the settings of `first` back, if they are still those that
        `set_animations` `left`."""
        try:
            now = self._read_animations_before()
        except AdbwireError as error:
            raise _not_put_back(error, *_first(first)) from error
        if now != left:
            msg = (
                "the settings of the animations were changed meanwhile and are left"
                f" as they are: now {now.described()}, at first it was"
                f" {first.described()}"
            )
            raise _state_failed("changed_meanwhile", msg, before=first, after=now)
        old = _Scales(*(_NORMAL if text is None else text for text in first))
        self._change_animations(first, old, back=True)
