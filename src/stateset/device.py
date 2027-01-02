"""`Device`: one connected Android device whose state can be changed."""

from __future__ import annotations

from stateset.apps import _AppsMixin
from stateset.darkmode import _DarkModeMixin
from stateset.rotation import _RotationMixin
from stateset.vibrate import _VibrateMixin
from uiprobe.device import Device as _ReadDevice


class Device(_ReadDevice, _AppsMixin, _DarkModeMixin, _RotationMixin, _VibrateMixin):
    """One connected Android device that can be read and whose state can be changed.

    It is `uiprobe.Device` (every read) plus starting and stopping an app,
    the dark mode, the rotation of the screen and the vibration (`launch`,
    `stop_app`, `set_dark_mode`, `set_rotation`, `vibrate`). The device is chosen
    when the object is created, with the same arguments as `uiprobe.Device`.

    Raises:
        TypeError: An argument has the wrong type.
        ValueError: An argument has a bad value.

    Both are raised before the adb server is contacted.
    """
