"""`Device`: one connected Android device whose state can be changed."""

from __future__ import annotations

from stateset.animations import _AnimationsMixin
from stateset.apps import _AppsMixin
from stateset.darkmode import _DarkModeMixin
from stateset.fontsize import _FontSizeMixin
from stateset.rotation import _RotationMixin
from stateset.vibrate import _VibrateMixin
from uiprobe.device import Device as _ReadDevice


class Device(
    _ReadDevice,
    _AnimationsMixin,
    _AppsMixin,
    _DarkModeMixin,
    _FontSizeMixin,
    _RotationMixin,
    _VibrateMixin,
):
    """One connected Android device that can be read and whose state can be changed.

    It is `uiprobe.Device` (every read) plus starting and stopping an app,
    the animations, the dark mode, the font size, the rotation of the screen and
    the vibration (`launch`, `stop_app`, `set_animations`, `set_dark_mode`,
    `set_font_size`, `set_rotation`, `vibrate`). The device is chosen
    when the object is created, with the same arguments as `uiprobe.Device`.

    Raises:
        TypeError: An argument has the wrong type.
        ValueError: An argument has a bad value.

    Both are raised before the adb server is contacted.
    """
