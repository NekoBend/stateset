"""`_RotationMixin`: the rotation of the screen, set through two settings.

Android keeps the rotation in two system settings: ``accelerometer_rotation``
(1: the screen follows how the device is held; 0: it is fixed) and
``user_rotation`` (where it is fixed: 0 to 3, in quarter turns from the
display's natural position). Tried on emulators at API 24, 36 and 37 and on a
foldable at API 37: with the two written in one shell request, the screen of an
app that does not fix its own rotation turned to each of the four positions.
Folding the foldable set ``user_rotation`` to 0, and unfolding it did not bring
the number back. A setting that was never written reads ``null`` (API 24 and
37); after a deletion API 36 read 0.

A natural position of 0 is upright on a phone and wide on a tablet that is
built wide, so the display's size is read too and decides which number a word
stands for. The two words for a device's own sides (1 and 3) follow Android's
defaults; a device can be configured with them the other way round.
"""

from __future__ import annotations

import re

# Imported at run time, not only for type checking, so that
# typing.get_type_hints() resolves the annotations of the public API.
from collections.abc import Callable  # noqa: TC003
from typing import Final, NamedTuple, Self

from adbwire.errors import AdbError, AdbwireError
from adbwire.failure import _EXIT_SUFFIX, EXIT_MARKER, _escaped, _lines
from stateset.errors import StateFailedError
from stateset.state import _StateSetState

AUTO: Final = "auto"


# What a fixed rotation is called, by ``user_rotation``, on a display that is
# upright in its natural position and on one that is wide.
_UPRIGHT: Final = ("portrait", "landscape", "reverse-portrait", "reverse-landscape")
_WIDE: Final = ("landscape", "reverse-portrait", "reverse-landscape", "portrait")


# Every value of `Device.set_rotation` and of ``stateset rotation``.
ROTATIONS: Final = (*_UPRIGHT, AUTO)


_AUTO_KEY: Final = "accelerometer_rotation"
_FIXED_KEY: Final = "user_rotation"


_GET: Final = "settings get system "
_PUT: Final = "settings put system "
_DELETE: Final = "settings delete system "


# The one read: both settings and the display's size, each with its exit status.
_READ_COMMAND: Final = (
    f"{_GET}{_AUTO_KEY}{_EXIT_SUFFIX}; {_GET}{_FIXED_KEY}{_EXIT_SUFFIX};"
    f" wm size{_EXIT_SUFFIX}"
)


_DONE: Final = EXIT_MARKER + "0"


_SIZE_LINE: Final = re.compile(
    r"(Physical|Override) size: ([1-9][0-9]{0,4})x([1-9][0-9]{0,4})"
)


_UNSET: Final = "null"


class _Settings(NamedTuple):
    """The two settings as they were read; None for one that is not set."""

    auto: int | None
    fixed: int | None

    def same_as(self, other: _Settings) -> bool:
        """Whether both mean the same: Android takes one that is not set as 0."""
        mine = (self.auto or 0, self.fixed or 0)
        return mine == (other.auto or 0, other.fixed or 0)

    def shown(self) -> dict[str, int | None]:
        """Return the two settings by their Android names."""
        return {_AUTO_KEY: self.auto, _FIXED_KEY: self.fixed}


class _Read(NamedTuple):
    """One read of the rotation: the settings, and the words of this display."""

    settings: _Settings
    words: tuple[str, str, str, str]

    @property
    def word(self) -> str:
        """The rotation as `Device.set_rotation` takes it."""
        return AUTO if self.settings.auto else self.words[self.settings.fixed or 0]


def _check_rotation(rotation: object) -> str:
    """Return `rotation` as a plain str when it is one of `ROTATIONS`."""
    if not isinstance(rotation, str):
        msg = f"rotation must be a str, not {type(rotation).__name__}"
        raise TypeError(msg)
    word = str.__str__(rotation)
    if word not in ROTATIONS:
        shown = ascii(word[:40]) + ("..." if len(word) > 40 else "")
        msg = f"rotation must be one of {', '.join(ROTATIONS)}, not {shown}"
        raise ValueError(msg)
    return word


def _sections(text: str) -> list[list[str]] | None:
    """The lines that each command of `_READ_COMMAND` printed, or None when the
    reply is cut or a command did not end with 0."""
    *lines, rest = _lines(text)
    found: list[list[str]] = []
    section: list[str] = []
    for line in lines:
        if line == _DONE:
            found.append(section)
            section = []
        elif line.startswith(EXIT_MARKER):
            return None
        else:
            section.append(line)
    return None if rest or section else found


def _setting(lines: list[str], highest: int) -> tuple[int | None] | None:
    """The value of one setting (None in it: not set), from 0 to `highest`; None
    when the lines are not one such value."""
    if lines == [_UNSET]:
        return (None,)
    for value in range(highest + 1):
        if lines == [str(value)]:
            return (value,)
    return None


def _wide(lines: list[str]) -> bool | None:
    """Whether the display is wide in its natural position, from ``wm size``; None
    when that cannot be read. The size that was set wins over the physical one."""
    sizes: dict[str, tuple[int, int]] = {}
    for line in lines:
        match = _SIZE_LINE.fullmatch(line)
        if match is None or match[1] in sizes:
            return None
        sizes[match[1]] = (int(match[2]), int(match[3]))
    size = sizes.get("Override") or sizes.get("Physical")
    return None if size is None else size[0] > size[1]


def _parse(text: str) -> _Read | None:
    """Read the reply to `_READ_COMMAND`; None when any part of it is unclear."""
    sections = _sections(text)
    if sections is None or len(sections) != 3:
        return None
    auto, fixed = _setting(sections[0], 1), _setting(sections[1], 3)
    wide = _wide(sections[2])
    if auto is None or fixed is None or wide is None:
        return None
    return _Read(_Settings(auto[0], fixed[0]), _WIDE if wide else _UPRIGHT)


def _write(key: str, value: int | None) -> str:
    """The command that gives the setting `key` its `value`; None deletes it."""
    return f"{_DELETE}{key}" if value is None else f"{_PUT}{key} {value}"


def _set_command(word: str, words: tuple[str, str, str, str]) -> str:
    """The request that sets `word` on a display with these `words`.

    A fixed rotation writes its number first: the other way round, the screen
    could turn to the old number for a moment.
    """
    if word == AUTO:
        return _write(_AUTO_KEY, 1) + _EXIT_SUFFIX
    number = _write(_FIXED_KEY, words.index(word))
    return f"{number} && {_write(_AUTO_KEY, 0)}{_EXIT_SUFFIX}"


def _restore_command(old: _Settings) -> str:
    """The request that puts both settings back; the one that matters for the
    screen first, so that it turns once."""
    commands = [_write(_FIXED_KEY, old.fixed), _write(_AUTO_KEY, old.auto)]
    if old.auto:
        commands.reverse()
    return " && ".join(commands) + _EXIT_SUFFIX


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
    details: dict[str, object] = {"state": "rotation", "reason": reason}
    for name, read in (("before", before), ("after", after)):
        if read is not None:
            details[name] = read.word
            details[f"{name}_settings"] = read.settings.shown()
    shown = _escaped(output.strip())
    if shown:
        details["output"] = shown
    return StateFailedError(message, details=details)


def _described(read: _Read) -> str:
    """The word and both settings, for a message."""
    settings = ", ".join(
        f"{key} {_UNSET if value is None else value}"
        for key, value in read.settings.shown().items()
    )
    return f"{read.word} ({settings})"


class RotationChange:
    """What `Device.set_rotation` did; with ``with`` it puts the old one back.

    Attributes:
        before: The rotation before, one of `ROTATIONS`.
        after: The rotation now: the one asked for.
        changed: Whether anything was sent; False when `before` was already the
            rotation asked for.

    At the end of a ``with`` block both settings are written back as they were,
    once, also when the block raised. They are left alone when nothing had been
    changed, and when the rotation is no longer the one that was set: then
    `StateFailedError` (``changed_meanwhile``) says what it is now. When the
    block raised, its own error goes on and a failure to put the rotation back
    is added to it as a note.
    """

    def __init__(
        self, before: str, after: str, restore: Callable[[], None] | None
    ) -> None:
        self.before = before
        self.after = after
        self.changed = restore is not None
        self._restore = restore

    def __repr__(self) -> str:
        return (
            f"RotationChange(before={self.before!r}, after={self.after!r},"
            f" changed={self.changed!r})"
        )

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        kind: type[BaseException] | None,
        error: BaseException | None,
        traceback: object,
    ) -> None:
        restore, self._restore = self._restore, None
        if restore is None:
            return
        if error is None:
            restore()
            return
        try:
            restore()
        except AdbwireError as failure:
            error.add_note(f"the rotation was not put back: {failure}")


class _RotationMixin(_StateSetState):
    """Setting the rotation of the screen."""

    # How the commands this mixin sends that change the device start (see
    # `adbwire.pin._PinMixin`).
    _CHANGING_PREFIXES = (_PUT, _DELETE)

    def set_rotation(self, rotation: str) -> RotationChange:
        """Set the rotation of the screen and check that the setting changed.

        `rotation` is one of `ROTATIONS`: ``portrait``, ``landscape``,
        ``reverse-portrait`` and ``reverse-landscape`` fix the screen there,
        ``auto`` lets it follow how the device is held.

        It stays so until somebody changes it. With ``with`` both settings are
        put back at the end (see `RotationChange`)::

            with device.set_rotation("landscape"):
                ...

        1. ``accelerometer_rotation``, ``user_rotation`` and ``wm size`` are
           read in one request. When one of them cannot be read, nothing is
           sent that changes the device.
        2. When the rotation is already the one asked for, nothing more is sent.
        3. The change is sent in one request, once, and never resent: the number
           in ``user_rotation``, then 0 in ``accelerometer_rotation``; for
           ``auto`` only 1 in ``accelerometer_rotation``.
        4. The settings are read again and have to be the ones asked for.

        This checks the settings, not the screen: an app that fixes its own
        rotation does not turn, and cars and TVs may ignore the settings. Only
        the first display is meant. Folding or unfolding a device can change
        the settings again.

        Raises:
            TypeError: `rotation` is not a str.
            ValueError: `rotation` is not one of `ROTATIONS`.
            StateFailedError: The rotation could not be read before
                (``unreadable_before``, nothing sent) or after the change
                (``unreadable_after``), or is not the one asked for after it
                (``not_changed``).
            AdbError: The adb protocol or a command failed. When this came after
                the change may have been sent, the message says so and
                ``details`` hold ``may_have_changed`` True. This holds for the
                errors below too.
            AdbServerUnavailableError: The adb server cannot be reached.
            DeviceNotFoundError: The device is gone, or (pinned) it has to be
                proven again first.
            DeviceOfflineError: The device is offline.
            DeviceUnauthorizedError: The device has not authorized this host.

        The first two are raised before the adb server is contacted.
        """
        word = _check_rotation(rotation)
        before = self._read_rotation_before()
        if before.word == word:
            return RotationChange(word, word, None)
        command = _set_command(word, before.words)
        after = self._change_rotation(command, before, lambda read: read.word == word)

        def restore() -> None:
            self._restore_rotation(before, after)

        return RotationChange(before.word, after.word, restore)

    def _rotation_reply(self) -> str:
        """Send the read."""
        return self._shell_text(_READ_COMMAND, read_only=True)

    def _read_rotation_before(self) -> _Read:
        """Read the rotation; nothing is changed when that fails."""
        reply = self._rotation_reply()
        read = _parse(reply)
        if read is None:
            msg = "the rotation could not be read; nothing was changed"
            raise _state_failed("unreadable_before", msg, output=reply)
        return read

    def _change_rotation(
        self, command: str, before: _Read, wanted: Callable[[_Read], bool]
    ) -> _Read:
        """Send `command` once and return the rotation read after it, which has
        to be the one `wanted`."""
        try:
            sent = self._shell_text(command)
        except AdbError as error:
            raise _may_have_changed(error) from error
        reported = _lines(sent)[-2:] == [_DONE, ""]
        if not reported:
            self._doubt(StateFailedError("the change did not report success"))
        try:
            reply = self._rotation_reply()
        except AdbwireError as error:
            raise _may_have_changed(error) from error
        after = _parse(reply)
        if after is None:
            msg = (
                "the change was sent, but the rotation could not be read after it;"
                f" before it was {_described(before)}"
            )
            raise _state_failed("unreadable_after", msg, before=before, output=reply)
        if not wanted(after):
            msg = (
                "the change was sent, but the rotation is not the one asked for:"
                f" before {_described(before)}, now {_described(after)}"
            )
            output = "" if reported else sent
            raise _state_failed(
                "not_changed", msg, before=before, after=after, output=output
            )
        return after

    def _restore_rotation(self, before: _Read, after: _Read) -> None:
        """Put the settings of `before` back, if they are still those of `after`."""
        try:
            now = self._read_rotation_before()
        except AdbwireError as error:
            raise _not_put_back(error, before) from error
        if not now.settings.same_as(after.settings):
            msg = (
                "the rotation was changed meanwhile and is left as it is:"
                f" now {_described(now)}, at first it was {_described(before)}"
            )
            raise _state_failed("changed_meanwhile", msg, before=before, after=now)
        old = before.settings
        self._change_rotation(
            _restore_command(old), before, lambda read: read.settings.same_as(old)
        )


def _not_put_back[E: AdbwireError](error: E, before: _Read) -> E:
    """Return `error` of the read before putting back as one that left the
    rotation as `Device.set_rotation` had set it."""
    details = {**error.details, "state": "rotation", "before": before.word}
    details["before_settings"] = before.settings.shown()
    msg = (
        f"{error.message}; the rotation was not put back:"
        f" at first it was {_described(before)}"
    )
    return type(error)(msg, details=details)


def _may_have_changed[E: AdbwireError](error: E) -> E:
    """Return `error` as one that came after the change may have been sent."""
    details = {**error.details, "state": "rotation", "may_have_changed": True}
    msg = f"{error.message}; the rotation may have changed"
    return type(error)(msg, details=details)
