"""stateset: change the state of an Android device.

Start and stop an app, turn the animations off, set the dark mode, the font size
and the rotation of the screen and vibrate (`Device`, which is `uiprobe.Device`
plus these), and the clipboard helper that the paste route of `uidrive` uses to put
text on the clipboard and clear it.
"""

# Also written in pyproject.toml; tests/test_version.py checks that they match.
__version__ = "0.1.0a1.dev0"

from adbwire.errors import InputFailedError
from stateset.animations import MAX_ANIMATION_SCALE, AnimationsChange
from stateset.apps import START_MIN_WAIT
from stateset.darkmode import DARK_MODES, DarkModeChange
from stateset.device import Device
from stateset.errors import StateFailedError
from stateset.fontsize import MAX_FONT_SIZE, MIN_FONT_SIZE, FontSizeChange
from stateset.rotation import ROTATIONS, RotationChange
from stateset.vibrate import (
    DEFAULT_VIBRATE_MS,
    MAX_VIBRATE_MS,
    MIN_VIBRATE_API,
    VibrateResult,
)
from uiprobe.errors import (
    AdbError,
    AdbServerUnavailableError,
    DeviceNotFoundError,
    DeviceOfflineError,
    DeviceUnauthorizedError,
    DumpError,
    ElementNotFoundError,
    ElementNotVisibleError,
    LaunchFailedError,
    MultipleDevicesError,
    MultipleElementsError,
    ScreenshotFailedError,
    UiprobeError,
)

__all__ = [
    "DARK_MODES",
    "DEFAULT_VIBRATE_MS",
    "MAX_ANIMATION_SCALE",
    "MAX_FONT_SIZE",
    "MAX_VIBRATE_MS",
    "MIN_FONT_SIZE",
    "MIN_VIBRATE_API",
    "ROTATIONS",
    "START_MIN_WAIT",
    "AdbError",
    "AdbServerUnavailableError",
    "AnimationsChange",
    "DarkModeChange",
    "Device",
    "DeviceNotFoundError",
    "DeviceOfflineError",
    "DeviceUnauthorizedError",
    "DumpError",
    "ElementNotFoundError",
    "ElementNotVisibleError",
    "FontSizeChange",
    "InputFailedError",
    "LaunchFailedError",
    "MultipleDevicesError",
    "MultipleElementsError",
    "RotationChange",
    "ScreenshotFailedError",
    "StateFailedError",
    "UiprobeError",
    "VibrateResult",
]
