"""`_RotationMixin`: the rotation of the screen, set through two settings.

Android keeps the rotation in two system settings: ``accelerometer_rotation``
(1: the screen follows how the device is held; 0: it is fixed) and
``user_rotation`` (where it is fixed: 0 to 3, in quarter turns from the
display's natural position). Tried on emulators at API 24, 36 and 37 and on a
foldable at API 37: with the two written in one shell request, the screen of an
app that does not fix its own rotation turned to each of the four positions.
The foldable kept the rotation for each posture: a change reached only the present
one, and folding or unfolding wrote what held for the other one. A setting that
was never written or was deleted reads ``null``. At API 36 and on the foldable,
Android itself wrote 0 less than a second after a deletion.

A natural position of 0 is upright on a phone and wide on a tablet that is
built wide, so the display's size is read too and decides which number a word
stands for. The two words for a device's own sides (1 and 3) follow Android's
defaults; a device can be configured with them the other way round.
"""

from __future__ import annotations

import contextlib
import re

# Imported at run time, not only for type checking, so that
# typing.get_type_hints() resolves the annotations of the public API.
from collections.abc import Callable  # noqa: TC003
from typing import Final, NamedTuple, Self

from adbwire.errors import AdbwireError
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


# The one read: both settings between two readings of the display's size, each with
# its exit status. A foldable keeps the settings for each posture: only when the two
# sizes are the same do the settings belong to that display.
_READ_COMMAND: Final = (
    f"wm size{_EXIT_SUFFIX};"
    f" {_GET}{_AUTO_KEY}{_EXIT_SUFFIX}; {_GET}{_FIXED_KEY}{_EXIT_SUFFIX};"
    f" wm size{_EXIT_SUFFIX}"
)


# Seconds to wait after ``user_rotation`` was set to 0 or a setting was deleted.
# Android can then write 0 there once more by itself, and that overwrites a change
# sent in between. Seen on emulators, with Android 16 and on a foldable with 17, up
# to about 0.7 seconds later.
_SETTLE: Final = 1.0


_DONE: Final = EXIT_MARKER + "0"


_SIZE_LINE: Final = re.compile(
    r"(Physical|Override) size: ([1-9][0-9]{0,4})x([1-9][0-9]{0,4})"
)


_UNSET: Final = "null"


# What ``settings delete`` prints for a setting that was there (seen at API 24,
# 36 and 37).
_DELETED: Final = "Deleted 1 rows"


class _Settings(NamedTuple):
    """The two settings as they were read; None for one that is not set."""

    auto: int | None
    fixed: int | None

    def shown(self) -> dict[str, int | None]:
        """Return the two settings by their Android names."""
        return {_AUTO_KEY: self.auto, _FIXED_KEY: self.fixed}


class _Read(NamedTuple):
    """One read of the rotation: the settings, and the words of this display.

    `size` is the display's own size, or the one that was set when only that is
    known. On a foldable it tells one posture from another.
    """

    settings: _Settings
    words: tuple[str, str, str, str]
    size: tuple[int, int]

    @property
    def word(self) -> str:
        """The rotation as `Device.set_rotation` takes it."""
        return AUTO if self.settings.auto else self.words[self.settings.fixed or 0]

    def same_display(self, other: _Read) -> bool:
        """Whether `other` was read from a display of the same `size` that is
        upright or wide like this one."""
        return (self.words, self.size) == (other.words, other.size)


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


def _display(
    lines: list[str],
) -> tuple[tuple[str, str, str, str], tuple[int, int]] | None:
    """The words of the display and its size as in `_Read`, from ``wm size``; None
    when that cannot be read. The display's form is that of the size that was set, and
    without one that of the physical size."""
    sizes: dict[str, tuple[int, int]] = {}
    for line in lines:
        match = _SIZE_LINE.fullmatch(line)
        if match is None or match[1] in sizes:
            return None
        sizes[match[1]] = (int(match[2]), int(match[3]))
    physical = sizes.get("Physical")
    size = sizes.get("Override") or physical
    if size is None:
        return None
    return _WIDE if size[0] > size[1] else _UPRIGHT, physical or size


def _parse(text: str) -> _Read | None:
    """Read the reply to `_READ_COMMAND`; None when any part of it is unclear, also
    when the display changed during the read."""
    sections = _sections(text)
    if sections is None or len(sections) != 4 or sections[0] != sections[3]:
        return None
    display = _display(sections[0])
    auto, fixed = _setting(sections[1], 1), _setting(sections[2], 3)
    if auto is None or fixed is None or display is None:
        return None
    return _Read(_Settings(auto[0], fixed[0]), *display)


def _write(key: str, value: int | None) -> str:
    """The command that gives the setting `key` its `value`; None deletes it."""
    return f"{_DELETE}{key}" if value is None else f"{_PUT}{key} {value}"


def _wanted(word: str, before: _Read) -> _Settings:
    """The two settings that `_set_command` leaves for `word`."""
    if word == AUTO:
        return _Settings(1, before.settings.fixed)
    return _Settings(0, before.words.index(word))


def _set_command(wanted: _Settings) -> str:
    """The request that sets the rotation of `wanted`.

    A fixed rotation writes its number first: the other way round, the screen
    could turn to the old number for a moment. ``auto`` leaves the number alone.
    """
    if wanted.auto:
        return _write(_AUTO_KEY, 1) + _EXIT_SUFFIX
    number = _write(_FIXED_KEY, wanted.fixed)
    return f"{number} && {_write(_AUTO_KEY, 0)}{_EXIT_SUFFIX}"


def _restore_command(old: _Settings) -> str:
    """The request that puts both settings back; the one that matters for the
    screen first, so that it turns once."""
    commands = [_write(_FIXED_KEY, old.fixed), _write(_AUTO_KEY, old.auto)]
    if old.auto:
        commands.reverse()
    return " && ".join(commands) + _EXIT_SUFFIX


def _succeeded(answer: str) -> bool:
    """Whether the reply of a change ends with the exit status 0."""
    return _lines(answer)[-2:] == [_DONE, ""]


def _is_back(now: _Settings, old: _Settings, answer: str) -> bool:
    """Whether `now` is `old` after both were written back with this `answer`.

    Android can write 0 into a deleted setting by itself (API 36). That counts
    only when the device says that it deleted this one: otherwise the 0 can be
    one that somebody else wrote.
    """
    # `_restore_command` deletes the number first when it deletes both.
    deleted = [at for at in (1, 0) if old[at] is None]
    lines = [line for line in _lines(answer) if line.startswith("Deleted ")]
    confirmed = (
        {at for at, line in zip(deleted, lines, strict=True) if line == _DELETED}
        if _succeeded(answer) and len(lines) == len(deleted)
        else set()
    )
    return all(
        now[at] == old[at] or (now[at] == 0 and at in confirmed) for at in (0, 1)
    )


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
        changed: Whether a change was sent; False when `before` was already the
            rotation asked for.

    At the end of a ``with`` block both settings are written back as they were,
    once, also when the block raised. They are left alone when nothing had been
    changed, when one of them is no longer what `Device.set_rotation` left, and
    when the display is another one, as after folding a device: its physical size
    differs, or it is wide and was upright, or the other way round (by the size
    that was set, when there is one). When only a size that was set is known, that
    size is compared. Then `StateFailedError` (``changed_meanwhile``) says what the
    settings are now. The
    settings are read right before they are written; a change by somebody else
    between the two is overwritten, as Android has no request that does both. When
    the device is folded just then, the settings of the other posture may have been
    written: the read after it raises `StateFailedError` (``not_changed``), unless
    the device was unfolded again by then.

    When the block raised, its own error goes on, and an error of the putting
    back is added to it as a note, when its class takes one. Only a
    `KeyboardInterrupt` (or another exception that is no `Exception`) during the
    putting back comes first.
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
        except Exception as failure:  # noqa: BLE001 - also one of a caller's pin watch
            # An exception class can refuse the note; its error still goes on.
            with contextlib.suppress(Exception):
                error.add_note(f"putting the rotation back failed: {failure}")


class _RotationMixin(_StateSetState):
    """Setting the rotation of the screen."""

    # How the commands this mixin sends that change the device start (see
    # `adbwire.pin._PinMixin`).
    _CHANGING_PREFIXES = (_PUT, _DELETE)

    def set_rotation(self, rotation: str) -> RotationChange:
        """Set the rotation of the screen and check the settings.

        `rotation` is one of `ROTATIONS`: ``portrait``, ``landscape``,
        ``reverse-portrait`` and ``reverse-landscape`` fix the screen there,
        ``auto`` lets it follow how the device is held.

        It stays so until somebody changes it. With ``with`` both settings are
        put back at the end (see `RotationChange`)::

            with device.set_rotation("landscape"):
                ...

        1. ``accelerometer_rotation`` and ``user_rotation`` are read in one
           request, with ``wm size`` before and after them. When one of them
           cannot be read or the two sizes differ, nothing is sent that changes
           the device.
        2. When the rotation is already the one asked for, nothing more is sent.
        3. The change is sent in one request, once, and never resent: the number
           in ``user_rotation``, then 0 in ``accelerometer_rotation``; for
           ``auto`` only 1 in ``accelerometer_rotation``.
        4. They are read again. The rotation has to be the one asked for and, for a
           fixed one, both settings the ones written, on the same display. When
           the number written was 0, this read comes a second later: Android can
           write 0 once more, which would overwrite a change sent next.

        This checks the settings, not the screen: an app that fixes its own
        rotation does not turn, and cars and TVs may ignore the settings. Only
        the first display is meant. A foldable keeps the rotation for each
        posture, so folding or unfolding it can change the settings again.

        Raises:
            TypeError: `rotation` is not a str.
            ValueError: `rotation` is not one of `ROTATIONS`.
            StateFailedError: The rotation could not be read before
                (``unreadable_before``, no change sent) or after the change
                (``unreadable_after``), or it or its settings are not the
                ones asked for after it, or the display changed meanwhile
                (``not_changed``).
            AdbError: The adb protocol or a command failed. When it came
                while or after the change was sent, the message says that the
                rotation may have changed, and ``details`` hold
                ``may_have_changed`` True. This holds for the errors below too.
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
        wanted = _wanted(word, before)

        def is_set(read: _Read, answer: str) -> bool:
            del answer  # the settings decide, whatever the command said
            # Somebody can have changed the number beside ``auto``: that is no
            # failure here, but it is not overwritten later.
            return read.word == word and (word == AUTO or read.settings == wanted)

        after = self._change_rotation(
            _set_command(wanted),
            before,
            is_set,
            settle=(wanted == _Settings(0, 0)),
        )

        def restore() -> None:
            self._restore_rotation(before, wanted)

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

    def _send_rotation(self, command: str, sent: list[str]) -> str:
        """Send `command` once, as a request that changes the device; it is put
        into `sent` right before it is written to the connection, so an error of
        that writing counts as one that came after it."""

        def noting(guard: Callable[[], None]) -> Callable[[], None]:
            def before_send() -> None:
                guard()  # refuses by raising
                sent.append(command)

            return before_send

        raw = self._call(
            lambda pin, guard: self._client.shell(
                self.serial, command, **pin, **self._extras(noting(guard))
            ),
            strict=True,
            changing=True,
        )
        return raw.decode("utf-8", errors="replace")

    def _change_rotation(
        self,
        command: str,
        before: _Read,
        is_right: Callable[[_Read, str], bool],
        *,
        settle: bool,
        back: bool = False,
    ) -> _Read:
        """Send `command` once and return the rotation read after it, for which
        `is_right` has to hold, on the same display. `before` is the rotation at
        first; `back` says that the command puts it back.

        `settle` says that Android may write the settings once more after the
        command (`_SETTLE`); the read then waits until that is over.
        """
        name = "the change back" if back else "the change"
        sent: list[str] = []
        try:
            answer = self._send_rotation(command, sent)
            if not _succeeded(answer):
                self._doubt(StateFailedError("the change did not report success"))
            if settle:
                self._sleep(_SETTLE)
            reply = self._rotation_reply()
        except AdbwireError as error:
            if sent:
                raise _may_have_changed(error, before, back=back) from error
            if back:
                raise _not_put_back(error, before) from error
            raise
        after = _parse(reply)
        if after is None:
            msg = (
                f"{name} was sent, but the rotation could not be read after it;"
                f" at first it was {_described(before)}"
            )
            raise _state_failed("unreadable_after", msg, before=before, output=reply)
        same_display = after.same_display(before)
        if not same_display or not is_right(after, answer):
            what = (
                "the rotation or its settings are not the ones asked for"
                if same_display
                else "the display changed meanwhile, as when a device is folded or"
                " unfolded, and another one may have been set"
            )
            msg = (
                f"{name} was sent, but {what}:"
                f" now {_described(after)}, at first it was {_described(before)}"
            )
            output = "" if answer.strip() == _DONE else answer
            raise _state_failed(
                "not_changed", msg, before=before, after=after, output=output
            )
        return after

    def _restore_rotation(self, before: _Read, left: _Settings) -> None:
        """Put the settings of `before` back, if they are still those that
        `set_rotation` `left`, on the same display.

        A foldable keeps the settings for each posture, and the two can be the
        same by chance: written in the other posture, they would change that one
        and leave the one that was changed as it is.
        """
        try:
            now = self._read_rotation_before()
        except AdbwireError as error:
            raise _not_put_back(error, before) from error
        if now.settings != left:
            msg = (
                "the rotation was changed meanwhile and is left as it is:"
                f" now {_described(now)}, at first it was {_described(before)}"
            )
            raise _state_failed("changed_meanwhile", msg, before=before, after=now)
        if not now.same_display(before):
            msg = (
                "the display changed meanwhile, as when a device is folded or"
                " unfolded, and the rotation is left as it is:"
                f" now {_described(now)}, at first it was {_described(before)}"
            )
            raise _state_failed("changed_meanwhile", msg, before=before, after=now)
        old = before.settings

        self._change_rotation(
            _restore_command(old),
            before,
            lambda read, answer: _is_back(read.settings, old, answer),
            settle=old.fixed == 0 or None in old,
            back=True,
        )


def _not_put_back[E: AdbwireError](error: E, before: _Read) -> E:
    """Return `error`, which came before anything was written back."""
    details = {**error.details, "state": "rotation", "before": before.word}
    details["before_settings"] = before.settings.shown()
    msg = (
        f"{error.message}; the rotation was not put back:"
        f" at first it was {_described(before)}"
    )
    return type(error)(msg, details=details)


def _may_have_changed[E: AdbwireError](error: E, before: _Read, *, back: bool) -> E:
    """Return `error`, which came after the change was sent."""
    details = {**error.details, "state": "rotation", "before": before.word}
    details["before_settings"] = before.settings.shown()
    details["may_have_changed"] = True
    what = "may or may not have been put back" if back else "may have changed"
    msg = f"{error.message}; the rotation {what}: at first it was {_described(before)}"
    return type(error)(msg, details=details)
