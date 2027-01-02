"""What the changes of a state share: the request, its reply and ``with``.

`stateset.rotation`, `stateset.darkmode` and `stateset.fontsize` read a
state, send one change and read it again. Here stands what does not depend on the
state.
"""

from __future__ import annotations

import contextlib

# Imported at run time, not only for type checking, so that
# typing.get_type_hints() resolves the annotations of the public API.
from collections.abc import Callable, Mapping  # noqa: TC003
from typing import ClassVar, Final, Generic, Self, TypeVar

from adbwire.errors import AdbwireError
from adbwire.failure import EXIT_MARKER, _lines
from stateset.state import _StateSetState

# The line after a command that ended with the exit status 0.
_DONE: Final = EXIT_MARKER + "0"


# The type of the values of a state. Not a type parameter of the class: those are
# not found by typing.get_type_hints() on ``__init__``.
V = TypeVar("V", str, float)


def _sections(text: str) -> list[list[str]] | None:
    """The lines that each command of a read printed, or None when the reply is
    cut or a command did not end with 0."""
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


def _succeeded(answer: str) -> bool:
    """Whether the reply of a change ends with the exit status 0."""
    return _lines(answer)[-2:] == [_DONE, ""]


def _not_put_back[E: AdbwireError](
    error: E, name: str, details: Mapping[str, object], first: str
) -> E:
    """Return `error`, which came before anything was written back. `name` is the
    state in a sentence, `first` what it was at first."""
    msg = f"{error.message}; {name} was not put back: at first it was {first}"
    return type(error)(msg, details={**error.details, **details})


def _may_have_changed[E: AdbwireError](
    error: E, name: str, details: Mapping[str, object], first: str, *, back: bool
) -> E:
    """Return `error`, which came after the change was sent; `back` says that the
    change put the state back."""
    what = "may or may not have been put back" if back else "may have changed"
    msg = f"{error.message}; {name} {what}: at first it was {first}"
    found = {**error.details, **details, "may_have_changed": True}
    return type(error)(msg, details=found)


class _StateChange(Generic[V]):  # noqa: UP046 (see V)
    """A change of a state that ``with`` puts back; `_name` is the state in a
    sentence, `V` the type of its values."""

    _name: ClassVar[str]

    def __init__(self, before: V, after: V, restore: Callable[[], None] | None) -> None:
        self.before = before
        self.after = after
        self.changed = restore is not None
        self._restore = restore

    def __repr__(self) -> str:
        return (
            f"{type(self).__name__}(before={self.before!r}, after={self.after!r},"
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
                error.add_note(f"putting {self._name} back failed: {failure}")


class _ChangeMixin(_StateSetState):
    """Sending a change of a state."""

    def _send_change(self, command: str, sent: list[str]) -> str:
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
