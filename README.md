# stateset

[![ci](https://github.com/NekoBend/stateset/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/NekoBend/stateset/actions/workflows/ci.yml) [![license](https://img.shields.io/badge/license-MIT-blue)](LICENSE) [![python](https://img.shields.io/badge/python-3.12%2B-blue)](#requirements)

stateset changes the state of an Android device through `adb`: it starts an app and waits until it is in front, stops an app, and makes the device vibrate. It is a command (`stateset`: [commands](docs/commands.md)) and a Python library ([Python guide](docs/python.md)).

| Command | What it does | Details |
| --- | --- | --- |
| `launch` | Starts an app and waits until it is in front; `--restart` stops it first. | [Launching an app](docs/commands.md#launching-an-app) |
| `vibrate` | Makes the device vibrate once, for example to find it; exit 0 does not prove that it vibrated. | [Making the device vibrate](docs/commands.md#making-the-device-vibrate) |

```console
$ stateset -s emulator-5554 vibrate --ms 2000
sent a 2000 ms vibration (API 36): cmd vibrator_manager synced -B -d uiprobe oneshot 2000
```

stateset is built on [uiprobe](https://github.com/NekoBend/uiprobe), which reads the screen of an app. It also holds the code that puts text on the device clipboard and clears it. No command of stateset uses that code; `uidrive type --via clipboard`, in the distribution [uidrive](https://github.com/NekoBend/uidrive), does.

## Status

stateset is alpha software: the command line, the JSON formats and the Python API may change in any later version. This is a development snapshot, version 0.1.0a1.dev0; no alpha is tagged yet.

It has been checked mostly on Android emulators, and in a few supervised runs on Samsung Galaxy phones (Android 16 and 17, including a foldable); other devices and Android versions may behave differently. A real vibration was not observed yet.

## Safety

- **Both commands change the device.** `launch --restart` stops the app first, which can lose what the app had not saved. `launch` sends the start at most once and, only with `--restart`, the stop at most once; `vibrate` sends its one request at most once. None of them is sent again.
- Use an emulator, or a test device with test accounts. Do not run stateset on a phone that holds your own accounts, payment methods or messages.
- stateset uses the device given with `-s`, else the one named in `ANDROID_SERIAL`, else the only ready device. List them first with `uiprobe devices` ([how to get that command](#installation)) or `adb devices`.

More in [docs/safety.md](docs/safety.md).

## Requirements

- Python 3.12 or newer.
- `adb` from the Android SDK Platform-Tools, and a device or emulator that adb can see. `vibrate` needs Android 8.0 (API 26) or newer.
- `git`, to install: stateset and its three dependencies are fetched from GitHub.

The dependencies are [uiprobe](https://github.com/NekoBend/uiprobe) (reads the device), [adbwire](https://github.com/NekoBend/adbwire) (talks to the adb server) and [adbguest](https://github.com/NekoBend/adbguest) (builds the clipboard helper). Each is fixed to one commit. Beside them, stateset uses only the Python standard library.

CI tests stateset on Linux and Windows with Python 3.12, 3.13 and 3.14. The tests that run a shell script are skipped on Windows. macOS is not tested in CI yet.

## Installation

Older versions of uiprobe contained stateset. When an environment holds such a uiprobe, uninstall it before you install stateset there (`pip uninstall uiprobe`, or `uv tool uninstall uiprobe`): two copies of one package in one environment write over each other's files. If that has happened already, [When packages were mixed](https://github.com/NekoBend/uiprobe#when-packages-were-mixed) says how to repair it.

In a virtual environment, with the commands `stateset` and `uiprobe` and the Python packages:

```sh
pip install git+https://github.com/NekoBend/stateset.git
```

or only the command `stateset`, in an environment of its own:

```sh
uv tool install git+https://github.com/NekoBend/stateset.git
```

`uv tool install` does not offer the command `uiprobe`; [install uiprobe](https://github.com/NekoBend/uiprobe#installation) in the same way when you want it too.

## Python

```python
from stateset import Device

device = Device()  # or Device("emulator-5554")
device.launch("com.example.shop", restart=True)  # returns once it is in front
print(device.dump().activity)  # every read of uiprobe.Device
device.stop_app("com.example.shop")
```

More in the [Python guide](docs/python.md).

## Network and privacy

stateset connects only to the adb server, which is on `127.0.0.1:5037` unless you choose another address. It makes no other network connection and no DNS lookup. How the adb server is started, and which data that involves, is described in [the network page of uiprobe](https://github.com/NekoBend/uiprobe/blob/main/docs/network.md).

## Documentation

- [docs/commands.md](docs/commands.md): the two commands.
- [docs/python.md](docs/python.md): `stateset.Device`.
- [docs/safety.md](docs/safety.md): what is sent, and the known limits.
- [docs/development.md](docs/development.md): running the checks and tests, and the rules of the source.
- Shared by the tools built on uiprobe, and kept there: [options](https://github.com/NekoBend/uiprobe/blob/main/docs/commands.md#options), [environment variables](https://github.com/NekoBend/uiprobe/blob/main/docs/commands.md#environment-variables), [JSON formats and exit codes](https://github.com/NekoBend/uiprobe/blob/main/docs/output.md).

## Contributing

Issues are welcome. Report a suspected vulnerability privately instead, as [SECURITY.md](SECURITY.md) describes. While stateset is alpha, pull requests are not accepted yet.

## License

MIT. See [LICENSE](LICENSE).
