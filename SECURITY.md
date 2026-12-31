# Security policy

## Reporting a vulnerability

Report a suspected vulnerability privately through GitHub: on the repository's **Security** tab, choose **Report a vulnerability**. This is the only channel for reports; there is no email address. Please do not open a public issue for a vulnerability. When you are not sure whether something is a security problem, report it privately anyway. A problem of one of the packages that stateset is built on goes to that package in the same way: [uiprobe](https://github.com/NekoBend/uiprobe/blob/main/SECURITY.md), which reads the device, [adbwire](https://github.com/NekoBend/adbwire/blob/main/SECURITY.md), which talks to the adb server, or [adbguest](https://github.com/NekoBend/adbguest/blob/main/SECURITY.md), which builds the clipboard helper. When you cannot tell which of them it is, report it here.

Please include the stateset commit you ran (the version number does not identify a snapshot), your operating system and Python version, your Platform-Tools version (`adb version`) and the Android version or API level of the device.

What a device prints can hold personal data. Leave such data out of a report, or replace it with made-up text.

## Supported versions

stateset is alpha software, and no version is tagged yet. Only the latest commit on the `main` branch is supported.

## What counts as a vulnerability

Any way to make stateset break a safety, network or privacy rule that its documentation states is a vulnerability. For example:

- stateset connects to an address other than the adb server, or makes a DNS lookup ([network and privacy](https://github.com/NekoBend/uiprobe/blob/main/docs/network.md)).
- An adb server that stateset starts through adbwire gets `ADB_SERVER_SOCKET`, `ANDROID_ADB_SERVER_ADDRESS` or `ANDROID_ADB_SERVER_PORT` from the environment, or sends mDNS queries ([network and privacy](https://github.com/NekoBend/uiprobe/blob/main/docs/network.md)). The docs of uiprobe record the mDNS check with Platform-Tools 37.0.1.
- `launch` sends a stop without `--restart`, sends the stop or the start more than once, sends a stop or a start that names another package than the one given, or sends a start when the launcher activity could not be read ([launching an app](docs/commands.md#launching-an-app)). Which activity Android then shows is up to Android and the app: it can be one of another package.
- `vibrate` sends `-f`, runs a vibrate command on a device below API 26, on API 26 to 28 for more than 200 ms, or on one whose `ro.build.version.sdk` could not be read (a `getprop` that did not exit with 0, output that does not end in a line feed, or a value that is not a number from 0 to 999 without leading zeros, read as the text `getprop` printed, less one line feed, for the property's text as Android prints it: command substitution drops NUL bytes), runs a form other than the one its level's row names, sends more than one request or sends it again, sends a duration outside 1 to 5000 ms (a repeated `--ms` included), or, on a pinned `Device`, sends its request through a transport that was not proven ([making the device vibrate](docs/commands.md#making-the-device-vibrate), [safety](docs/safety.md#what-is-sent)).
- Another app on the device can change the file of the clipboard helper before it starts, or get its own code started in its place ([safety](docs/safety.md#what-is-sent)). Commits before `369c753` lack the complete fix for this ([changelog](CHANGELOG.md)).
- The clipboard helper, which `uidrive type --via clipboard` uses, breaks a rule that the [safety notes of uidrive](https://github.com/NekoBend/uidrive/blob/main/docs/safety.md) state for it.

[docs/safety.md](docs/safety.md) also lists known limits. For example, `vibrate` exiting with 0 while the device did not vibrate (silent mode, Do Not Disturb, the vibration settings, an emulator, or on API 31 to 33 and early API 34 a vibrator service that ignores the shell as a background process) is documented behaviour. A limit as the docs describe it can go in an ordinary issue. If you find a security impact that the docs do not describe, report it privately.
