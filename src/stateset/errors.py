"""`StateFailedError`: a state of the device was not changed as asked."""

from __future__ import annotations

from adbwire.errors import AdbwireError


class StateFailedError(AdbwireError):
    """A state of the device could not be read, or is not the one asked for.

    ``details`` hold ``state``, the name of the state (``"rotation"``,
    ``"animations"``, ``"dark-mode"`` or ``"font-size"``), and ``reason``:

    - ``unsupported``: the device's Android does not have the state or the value
      asked for. Nothing that changes the device was sent.
    - ``unreadable_before``: the present value could not be read. Nothing that
      changes the device was sent.
    - ``changed_meanwhile``: the value to put back was not written, because the
      present one is no longer the one that stateset had set, or the display or
      the device is no longer the same. Nothing that changes the device was sent.
    - ``unreadable_after``: the change was sent, and the value could not be read
      after it. The device may have changed.
    - ``not_changed``: the change was sent, and what was read after it is not
      what was asked for, or comes from another display or device. A part of it
      may have changed.

    ``before`` and ``after`` are the value before and after, in the words of the
    command; one that was not read is missing.
    """

    code = "state_failed"
