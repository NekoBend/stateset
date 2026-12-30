# stateset

[![ci](https://github.com/NekoBend/stateset/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/NekoBend/stateset/actions/workflows/ci.yml) [![license](https://img.shields.io/badge/license-MIT-blue)](LICENSE) [![python](https://img.shields.io/badge/python-3.12%2B-blue)](#requirements)

Start and stop Android apps and make a device vibrate, from the command line or
from Python.

```console
$ stateset launch com.example.shop
launched com.example.shop
$ stateset vibrate --ms 2000
sent a 2000 ms vibration (API 36): cmd vibrator_manager synced -B -d uiprobe oneshot 2000
```

- **Waits:** `launch` returns when the app is in front, or fails with a reason.
- **Sends once:** a stop, a start or a vibration is never sent a second time.
- **Reads too:** in Python, the device object can also read the screen
  ([uiprobe](https://github.com/NekoBend/uiprobe)).

**Status: alpha.** This is a development snapshot, version 0.1.0a1.dev0. Anything
may change in a later version.

## Installation

stateset is not on PyPI. Install it from GitHub (git is needed):

```sh
pip install git+https://github.com/NekoBend/stateset.git
```

Only the command, in an environment of its own:

```sh
uv tool install git+https://github.com/NekoBend/stateset.git
```

**Is an older uiprobe installed there?** Older versions contained stateset.
Uninstall that uiprobe first
([why, and how to repair it](docs/installation.md#an-older-uiprobe-in-the-same-environment)).

## What it can do

| You want to | Use | More |
| --- | --- | --- |
| start an app and wait until it is in front | `stateset launch PACKAGE` | [commands.md](docs/commands.md#launching-an-app) |
| stop it first, then start it | `stateset launch PACKAGE --restart` | [commands.md](docs/commands.md#launching-an-app) |
| make the device vibrate, for example to find it | `stateset vibrate` | [commands.md](docs/commands.md#making-the-device-vibrate) |
| do the same from Python | `Device.launch()`, `Device.vibrate()` | [python.md](docs/python.md) |
| only stop an app | `Device.stop_app()` (Python only) | [python.md](docs/python.md) |

## Examples

Restart a slow app on one device, with a time limit of 20 seconds in place of 10
([what it limits](docs/commands.md#launching-an-app)):

```sh
stateset -s emulator-5554 launch com.example.shop --restart --timeout 20
```

Start an app from Python, read its screen, and stop it:

```python
from stateset import Device

device = Device()  # or Device("emulator-5554")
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
  `ANDROID_SERIAL`, else the only ready one. `adb devices` lists them.
- **`launch` checks which app is in front, not which screen it shows**
  ([what it checks](docs/commands.md#launching-an-app)).
- **Exit 0 of `vibrate` does not prove that the device vibrated.** Silent mode, for
  example, can suppress it ([why](docs/commands.md#making-the-device-vibrate)).
- **stateset may run `adb start-server`** when no server answers at the default
  address. `--no-start-server` prevents it ([network](docs/safety.md#network)).
- **It connects only to the adb server**, by default the one on this computer
  ([network](docs/safety.md#network)).
- **Checked mostly on emulators**, and in a few runs on Samsung phones. A real
  vibration was not observed yet ([safety](docs/safety.md)).

## Requirements

- Python 3.12 or newer. Tested on Linux and Windows, not on macOS.
- `adb` from the Android SDK Platform-Tools, and a device or emulator.
- `vibrate` needs Android 8.0 (API 26) or newer.

## Documentation

| Page | About |
| --- | --- |
| [installation.md](docs/installation.md) | the two ways to install, an older uiprobe, the dependencies |
| [commands.md](docs/commands.md) | `launch` and `vibrate`: options, output, errors |
| [python.md](docs/python.md) | `stateset.Device` |
| [safety.md](docs/safety.md) | what is sent, and the known limits |
| [development.md](docs/development.md) | the checks, the tests, the rules of the source |
| [options](https://github.com/NekoBend/uiprobe/blob/main/docs/commands.md#options), [environment variables](https://github.com/NekoBend/uiprobe/blob/main/docs/commands.md#environment-variables) | shared by the tools built on uiprobe, and kept there |
| [output](https://github.com/NekoBend/uiprobe/blob/main/docs/output.md) | JSON formats and exit codes, kept there too |

## Questions and contributions

- Bugs and questions: [GitHub issues](https://github.com/NekoBend/stateset/issues)
- Security problems: privately, see [SECURITY.md](SECURITY.md)
- Pull requests are not accepted while stateset is in alpha.

## Development

With [uv](https://docs.astral.sh/uv/), from the repository root. No device is
needed: the tests use a fake adb server.

```sh
uv sync
uv run pytest
uv run ruff check .
uv run ruff format --check .
uv run ty check
```

## License

MIT. See [LICENSE](LICENSE).
