# stateset

[![ci](https://github.com/NekoBend/stateset/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/NekoBend/stateset/actions/workflows/ci.yml) [![license](https://img.shields.io/badge/license-MIT-blue)](LICENSE) [![python](https://img.shields.io/badge/python-3.12%2B-blue)](#requirements)

Start and stop Android apps, turn the animations off, set the dark mode, the font
size and the rotation of the screen and make a device vibrate, from the command line
or from Python.

On an emulator or a test device, with a package that is installed there:

```console
$ stateset -s emulator-5554 launch com.example.shop
launched com.example.shop
$ stateset -s emulator-5554 rotation landscape
rotation: auto -> landscape
to put it back: stateset -s emulator-5554 --adb-server tcp:127.0.0.1:5037 rotation auto
$ stateset -s emulator-5554 vibrate --ms 200
sent a 200 ms vibration (API 36): cmd vibrator_manager synced -B -d uiprobe oneshot 200
```

- **Waits:** `launch` returns when the app is in front, or fails with a reason.
- **No resending:** one call sends its stop, its start, its change of a
  setting or its vibration at most once, also when the reply is lost.
- **Reads too:** in Python, the device object can also read the screen
  ([uiprobe](https://github.com/NekoBend/uiprobe)).

**Status: alpha.** This is a development snapshot, version 0.1.0a1.dev0; no alpha is
tagged yet. Anything may change in a later version.

## Installation

**Is an older uiprobe in the same environment?** Older versions contained stateset.
Uninstall that uiprobe first
([why, and how to repair it](docs/installation.md#an-older-uiprobe-in-the-same-environment)).

stateset is not on PyPI. In a virtual environment, install it from GitHub (git is
needed):

```sh
pip install git+https://github.com/NekoBend/stateset.git
```

Only the command, in an environment of its own:

```sh
uv tool install git+https://github.com/NekoBend/stateset.git
```

## What it can do

| You want to | Use | More |
| --- | --- | --- |
| start an app and wait until it is in front | `stateset -s SERIAL launch PACKAGE` | [commands.md](docs/commands.md#launching-an-app) |
| stop it first, then start it | `stateset -s SERIAL launch PACKAGE --restart` | [commands.md](docs/commands.md#launching-an-app) |
| turn the animations off, for steadier tests | `stateset -s SERIAL animations off` | [commands.md](docs/commands.md#turning-the-animations-off) |
| set the dark mode (from Android 10) | `stateset -s SERIAL dark-mode on` | [commands.md](docs/commands.md#setting-the-dark-mode) |
| set the font size | `stateset -s SERIAL font-size 1.3` | [commands.md](docs/commands.md#setting-the-font-size) |
| fix the screen at a rotation, or let it follow the device again | `stateset -s SERIAL rotation landscape` | [commands.md](docs/commands.md#setting-the-rotation) |
| make the device vibrate, for example to find it | `stateset -s SERIAL vibrate --ms 200` | [commands.md](docs/commands.md#making-the-device-vibrate) |
| do the same from Python | `device.launch(PACKAGE)`, `device.set_animations("off")`, `device.set_dark_mode("on")`, `device.set_font_size(1.3)`, `device.set_rotation("landscape")`, `device.vibrate(200)` | [python.md](docs/python.md) |
| only stop an app | `device.stop_app(PACKAGE)` (Python only) | [python.md](docs/python.md) |

`SERIAL` is the serial of your test device, as the adb server that stateset uses
lists it ([how to list them](docs/safety.md#real-devices-and-test-accounts)).

## Examples

Restart an app that is slow to start, with a `--timeout` above the default of 10 seconds
([what it covers](docs/commands.md#launching-an-app)):

```sh
stateset -s emulator-5554 launch com.example.shop --restart --timeout 20
```

Start an app from Python, read its screen, and stop it:

```python
from stateset import Device

device = Device("emulator-5554")
device.launch("com.example.shop")
print(device.dump().activity)
device.stop_app("com.example.shop")
```

## Good to know

- **Stopping an app can lose what it had not saved.** This holds for `--restart`
  and `stop_app()` ([safety](docs/safety.md)).
- **Use an emulator or a test device**, not a phone with your own accounts,
  payment methods or messages
  ([safety](docs/safety.md#real-devices-and-test-accounts)).
- **Check which device is used:** the one given with `-s`, else the one named in
  `ANDROID_SERIAL`, else the only ready one. `uiprobe devices` lists them, with the
  same options for the server ([how to get it](docs/installation.md)).
- **`launch` checks which app is in front, not which screen it shows**
  ([what it checks](docs/commands.md#launching-an-app)).
- **Exit 0 of `animations` means that the settings are the ones asked for, not that
  nothing moves:** a video or a web page goes on
  ([limits](docs/commands.md#limits-of-animations)).
- **Exit 0 of `dark-mode` means that the setting is the one asked for, not that the
  screen is dark or light:** an app can have no dark look
  ([limits](docs/commands.md#limits-of-dark-mode)).
- **Exit 0 of `font-size` means that the setting is the one asked for:** an app can
  choose its own text sizes ([limits](docs/commands.md#limits-of-font-size)).
- **Exit 0 of `rotation` means that the settings are the ones asked for, not that
  the screen turned.** It was tried on emulators (Android 7.0, 16, 17 and a
  foldable with 17) and on a Samsung phone (Android 17), not on a tablet that is
  built wide, or an app that fixes its rotation ([limits](docs/commands.md#setting-the-rotation)).
- **Exit 0 of `vibrate` does not prove that the device vibrated.** Silent mode, for
  example, can suppress it ([why](docs/commands.md#making-the-device-vibrate)).
- **stateset may run `adb start-server`** when no server answers at the default
  address. `--no-start-server` prevents it ([network](docs/safety.md#network)).
- **It connects only to the adb server**, by default the one on this computer
  ([network](docs/safety.md#network)).
- **Checked mostly on emulators**, and in a few runs on Samsung phones. A real
  vibration was not observed yet ([safety](docs/safety.md)).

## Requirements

- Python 3.12 or newer. CI tests on Linux and Windows, not on macOS.
- `adb` from the Android SDK Platform-Tools, and a device or emulator.
- `vibrate` needs Android 8.0 (API 26) or newer. Android 8.0 to 9 (API 26 to 28) accept
  at most `--ms 200`, less than the default of 500.

## Documentation

| Page | About |
| --- | --- |
| [installation.md](docs/installation.md) | the two ways to install, an older uiprobe, the dependencies |
| [commands.md](docs/commands.md) | `launch`, `animations`, `dark-mode`, `font-size`, `rotation` and `vibrate`: options, output, errors |
| [python.md](docs/python.md) | `stateset.Device` |
| [safety.md](docs/safety.md) | what is sent, and the known limits |
| [development.md](docs/development.md) | the checks, the tests, the rules of the source |
| [CHANGELOG.md](CHANGELOG.md) | what changed, and a security fix for pasting text with uidrive |
| [options](https://github.com/NekoBend/uiprobe/blob/main/docs/commands.md#options), [environment variables](https://github.com/NekoBend/uiprobe/blob/main/docs/commands.md#environment-variables) | shared by the tools built on uiprobe, and kept there |
| [output](https://github.com/NekoBend/uiprobe/blob/main/docs/output.md) | JSON formats and exit codes, kept there too |

## Questions and contributions

- Bugs and questions: [GitHub issues](https://github.com/NekoBend/stateset/issues)
- Security problems: privately, see [SECURITY.md](SECURITY.md)
- Pull requests are not accepted while stateset is in alpha.

## Development

`uv sync`, then `uv run pytest`. No device is needed: the tests use a fake adb server.
The other checks and the rules of the source: [development.md](docs/development.md).

## License

MIT. See [LICENSE](LICENSE).
