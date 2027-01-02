# stateset commands

`stateset` changes the state of the device: `launch` starts an app, `animations` turns the animations off or on, `dark-mode` sets the dark mode, `font-size` sets the font size, `rotation` sets the rotation of the screen and `vibrate` makes the device vibrate once. The options that every command takes (`-s`, `--adb`, `--adb-server`, `--no-start-server`, `--json`) and the environment variables are described once, in [Options](https://github.com/NekoBend/uiprobe/blob/main/docs/commands.md#options) and [Environment variables](https://github.com/NekoBend/uiprobe/blob/main/docs/commands.md#environment-variables); the exit codes are in [Output](https://github.com/NekoBend/uiprobe/blob/main/docs/output.md#exit-codes). Error and warning lines on stderr start with `stateset:`.

## Launching an app

`stateset launch PACKAGE` starts an app through its launcher activity and waits until it is the app in front. `PACKAGE` follows the Android package rule: two or more dot-separated segments, each an ASCII letter followed by ASCII letters, digits or underscores, at most 255 characters. Anything else is a usage error (exit 2) before the adb server is contacted, so a name can never carry shell syntax to the device.

```console
$ stateset launch com.example.shop
launched com.example.shop
$ stateset launch com.example.shop --restart --timeout 20
launched com.example.shop
```

The previous version of uiprobe started apps with `monkey -p PACKAGE -c android.intent.category.LAUNCHER 1`. That turned the device's auto-rotate setting on (the system setting `accelerometer_rotation` went from 0 to 1), seen on API 24 and API 36 emulators and on a Samsung API 36 phone. stateset starts apps with `am start`, which does not change it: on an API 36 emulator, the system, global and secure settings read before and after `stateset launch`, `stateset launch --restart` and a short crawl showed no setting whose value changed (auto-rotate stayed off; only new keys appeared, as they also do when nothing is sent). `monkey` is never sent, and there is no fallback to it. The commands below go through the `shell:` service, each once and never resent.

First stateset reads the app's launcher activity (this changes nothing on the device):

```sh
cmd package resolve-activity --brief -c android.intent.category.LAUNCHER PACKAGE; echo uiprobe-exit:$?
```

Its output must be zero or more lines of the form `priority=0 preferredOrder=0 match=0x108000 specificIndex=-1 isDefault=true`, then exactly one line `PACKAGE/CLASS`, with exactly `PACKAGE` before the slash and a class made of dot-separated parts of ASCII letters, digits, `_` and `$` (it may start with `.`, at most 255 characters), and then the line `uiprobe-exit:0`, last. Empty lines, and one carriage return at the end of each line, are ignored. Anything else stops the launch before anything is sent that changes the device (`launcher_unreadable`): `No activity found` for a package that is not installed or has no launcher activity, another exit status, or output that ends early (without the last line, a component cut off at the end of the output is never taken).

With `--restart` the app is then stopped with `am force-stop --user current PACKAGE; echo uiprobe-exit:$?`, and only after a stop that reported success does the launch go on. Nothing checks that the app is still stopped when the start goes out. The stop names the current Android user, so it no longer reaches the app in other users or profiles (for example a work profile), which `am force-stop` without `--user` stops as well; the start below also names `--user current`, its default, explicitly. Accepted limits: Android resolves `current` again for each request, so when the device switches to another user between the stop and the start, the stop reaches the app of the user that was current then and the start the app of the new current user. The check that the app is in front after the start (below) compares only the package, not its Android user, so a copy of the app in another user or profile, which the stop no longer reaches, can take the focus and pass that check. The app loses any state it has not saved. The stop must print the line `uiprobe-exit:0` with its line feed (a carriage return before the line feed is allowed) as the last non-empty line and nothing else, empty lines aside (on the measured API 24 and API 36 emulators a stop printed nothing, also for an app that is not running or not installed; that was measured before `--user current` was added); otherwise the start is not sent. A status that is not 0 to 255, or a marker line cut before its line feed, is a failure. Then the launcher activity is read again, and the start uses that second read, since the launcher can change while the app stops (as with `monkey`, which picked it after the stop). When that second read fails, the start is not sent: the exit is 15 with `launcher_unreadable` and `details.force_stopped` `true` (the app was stopped and not started). Any other error of that read (a device error such as a timeout) keeps its own code and also carries `details.force_stopped` `true`. Without `--restart` the app is not stopped, and Android decides what the start of the launcher activity does to an app that is already running: often it comes forward with the screen that was open. stateset checks which app is in front, not which of its screens, with `--restart` too. Read the screen (`uiprobe dump`) before you go on with anything that depends on it.

Then the app is started, with `PACKAGE/CLASS` as read:

```sh
am start -W --user current -a android.intent.action.MAIN -c android.intent.category.LAUNCHER -n PACKAGE/CLASS; echo uiprobe-exit:$?
```

The start counts as successful only when all of this holds (empty lines are ignored, and one CR at the end of each line is cut):

- No line holds a control character, and no line starts with `Error` (API 24 prints `Error type 3` and `Error: Activity class {...} does not exist.` with exit status 0, so the status alone proves nothing).
- The last line is `uiprobe-exit:0`.
- Exactly one line `Starting: Intent { act=android.intent.action.MAIN cat=[android.intent.category.LAUNCHER] cmp=PACKAGE/CLASS }` names the component that was sent (in its short `.Name` or its full spelling).
- Exactly one line `Status: ok`.
- Exactly one line `Activity: PACKAGE/CLASS` for the same package (a reply that names another package is waited on below, and fails with `other_activity` only when the app does not come to the front). The class may differ: Settings, started as `.Settings`, reports `.homepage.SettingsHomepageActivity` on a Samsung API 36 phone and an API 36 emulator.
- Any other line is one of these, each at most once: one of the two warnings seen when the app was already running (`Warning: Activity not started, intent has been delivered to currently running top-most instance.` and `Warning: Activity not started, its current task has been brought to the front`), `LaunchState: COLD`, `LaunchState: WARM`, `LaunchState: HOT` or `LaunchState: UNKNOWN (0)` (the values seen; another one fails the start with `unexpected_output`, a message that says the LaunchState value is unknown, and the line in `details.output`), `ThisTime: N`, `TotalTime: N`, `WaitTime: N` and `Complete`.

`-W` makes `am start` wait until the launch is done; its reply may stay silent for `--timeout` seconds (at least 1 second), else the launch fails with `start_timeout`, and whether the app started is unknown.

Then stateset reads the foreground app (as `Device.foreground` does) about every 0.5 seconds, at least once, until it equals `PACKAGE`; `--timeout SECONDS` (a plain decimal number from 0 to 600 of at most 32 characters, default 10) limits the wait. The timeout is the latest time a read may start, not a limit on the whole wait: a read that started in time still counts, so the wait can run past the timeout by the time of that read, and by how late a pause ends when the system wakes it late. This check is made even when `am start` reported success.

Each request selects the device by its serial, as for every other command. Choosing the device, which comes first, can start the adb server when none is running, unless `--no-start-server` is given. The launch that follows never starts one: it uses only the server that is there (`adb_server_unavailable` with `details.start_skipped` `in_launch` when it is gone; start it and launch again). After its first request, the launch ends at the first request that fails, and nothing more is sent. The error is that of the request, for example `device_offline` (exit 5). When a read of the app in front hid the failure, it is `adb_error` with `details.reason` `launch_interrupted`. Accepted limit: if the device behind the serial is replaced between the launcher read and the start, the start uses the component read just before; it fails, or opens that component of the same package on the new device.

Limit: the `LaunchState:` values seen and accepted are `COLD`, `WARM`, `HOT` and `UNKNOWN (0)`. With any other value the start is not taken as a success: the launch fails with `unexpected_output`, although the app may have started.

`launch` starts the app on whatever device is selected and does not check what was in front before. It exits with 15 (`launch_failed`) when it cannot be sure the app is in front; `details.reason` says why:

| `details.reason` | Meaning |
| --- | --- |
| `launcher_unreadable` | The launcher activity could not be read on this device: the package is not installed, has no launcher activity, the read did not end with exit status 0, or the output had another shape. `details.output` is the first line that is not blank, stripped of spaces and tabs, cut to 200 characters and escaped. Nothing was stopped or started, except with `details.force_stopped` `true`: with `--restart` the read after the stop failed, so the app was stopped and not started. |
| `stop_failed` | With `--restart`, `am force-stop --user current` reported an exit status other than 0 (`details.exit_status`), no exit status, or printed something (`details.output`, escaped); each is set only when known. The start was not sent. |
| `start_failed` | `am start` printed a line starting with `Error`, or reported an exit status other than 0 (`details.exit_status`). `details.output` is the `Error:` line (else the first `Error` line, else the first line that is not blank), cut to 200 characters and escaped. |
| `other_activity` | `am start` reported success, but its `Activity:` line names an activity of another app (`details.activity`, escaped; `details.output` is that line). Seen on an API 36 emulator: after a tap on the Settings search bar opened a screen of `com.google.android.settings.intelligence` and Settings was force-stopped, starting Settings brought that screen back. The system's own activities count too (owner `android`, such as the chooser `android/com.android.internal.app.ResolverActivity`). The app is waited on as after any start, and this is reported only when it is still not in front after `--timeout`. |
| `unexpected_output` | `am start` did not report the success described above; `details.output` is the line at fault, or else its first line that is not blank, cut to 200 characters and escaped. The app may still have started. |
| `start_timeout` | The reply of `am start -W --user current` did not come: it stayed silent for `details.timeout` seconds. Whether the app started is unknown. |
| `not_in_front` | The start reported success, but the app was not in front within the timeout; `details.foreground` is the last package seen, escaped and, past 1000 characters, cut and ended with `...` (`null` when unknown) and `details.timeout` the limit. The app may still have started. |

With `--json` the result is a `uiprobe.action/1` object (see [Output formats](https://github.com/NekoBend/uiprobe/blob/main/docs/output.md)); `restart` is always written.

`stateset launch` stops the app only with `--restart`. A pressing crawl of [uicrawl](https://github.com/NekoBend/uicrawl) has the opposite default.

## Turning the animations off

`stateset animations VALUE` turns the animations of the selected device off or on, for example so that an automatic test does not meet a screen that is still moving.

| `VALUE` | Meaning |
| --- | --- |
| `off` | no animations: the three factors are 0 |
| `on` | the normal length: the three factors are 1.0 |
| `WINDOW,TRANSITION,ANIMATOR` | three factors to the normal length, such as `1.0,0.5,1.0` |

The three factors are for a window that opens or closes, for the change from one screen to another and for the animations that apps make with Android's animators. With them, a device where they differed can be put back. Each is a plain decimal number from 0 to 10 with at most 32 characters; when it has a decimal point, a digit stands on each side. Anything else is a usage error (exit 2) before the adb server is contacted:

```console
$ stateset -s emulator-5554 animations off
animations: 1.0,0.5,1.0 -> off
to put it back: stateset -s emulator-5554 --adb-server tcp:127.0.0.1:5037 animations "1.0,0.5,1.0"
$ stateset -s emulator-5554 animations off
animations: off (no change)
$ stateset -s emulator-5554 animations 0
stateset: error: VALUE needs on, off or three plain decimal numbers from 0 to 10 (each at most 32 characters) with commas between them, such as 1.0,0.5,1.0, not '0'
```

The factors stay until somebody changes them. The command that puts them back is built as for [`rotation`](#setting-the-rotation); three factors stand in quotes, which keep their exact digits in PowerShell too.

With `--json` the result is `{"schema": "uiprobe.action/1", "action": "animations", "before": "on", "after": "off", "changed": true, "device": {"serial": "emulator-5554"}}`. `before` and `after` are `"on"`, `"off"` or the three factors, such as `"1.0,0.5,1.0"`. `changed` is `false` when the device already had the value asked for.

### What animations reads and sends

1. **Read** the three settings, in one request:

   `settings get global window_animation_scale; echo uiprobe-exit:$?; settings get global transition_animation_scale; echo uiprobe-exit:$?; settings get global animator_duration_scale; echo uiprobe-exit:$?`

   Each must print one plain decimal number from 0 to 10 with at most 32 characters, or `null` (not set, which counts as 1.0), with exit status 0. Anything else stops here, and nothing that changes the device is sent.

2. **Compare.** When the three factors are already the ones asked for, no change is sent. `1`, `1.0` and `1.00` are the same here.
3. **Change**, in one request that is sent once and never resent:

   `settings put global window_animation_scale WINDOW && settings put global transition_animation_scale TRANSITION && settings put global animator_duration_scale ANIMATOR; echo uiprobe-exit:$?`

4. **Read again** with the request of step 1. Each must hold the text that was written.

### Errors of animations

It exits with 18 (`state_failed`, `details.state` `animations`) in these cases:

| `details.reason` | Meaning | Extra details |
| --- | --- | --- |
| `unreadable_before` | The settings could not be read. Nothing that changes the device was sent. | `output` |
| `unreadable_after` | The change was sent, and the settings could not be read after it. The device may have changed. | `before`, `before_settings`, `output` |
| `not_changed` | The change was sent, and a setting read after it does not hold the text that was written, also when its number is the same. Some of them may have changed. | `before`, `before_settings`, `after`, `after_settings`; `output` unless the change printed only `uiprobe-exit:0` |

`before` and `after` are values as in the JSON result. `before_settings` and `after_settings` hold the three settings by their Android names, each as the text that was read, `null` when not set. `output` is as in [Errors of rotation](#errors-of-rotation).

Connection and device errors keep their own codes. When one came while or after the change was sent, the message goes on with `; the setting of the animations may have changed` and what it was at first, and `details` also hold `state` `animations`, `before`, `before_settings` and `may_have_changed` `true`. Without `may_have_changed`, no change was sent.

### Limits of animations

- Exit 0 means that the settings read are the ones asked for, not that nothing moves. What an app moves in its own way, such as a video, a game or a web page, goes on. In battery saver mode Android can turn off the animations of apps whatever the setting says.
- A setting that holds the text `null` cannot be told from one that is not there.
- Android stores any text in these settings, also one that is no number (seen on emulators). When another program wrote such a text or a factor above 10, stateset cannot read it (`unreadable_before`) and does not change it; `adb -s SERIAL shell settings put global NAME 1.0` does, for that setting and device and through the same adb server.
- On a device where a setting was not there, the printed command leaves it at 1.0, which counts the same.
- When somebody deletes one of the settings, Android goes on with the factor that it had (seen on emulators with Android 7.0 and 16). stateset then reads it as 1.0. `animations off` and then `animations on` makes it so.
- It was tried on emulators (Android 7.0, 16 and 17), not on a phone. On two of them (7.0 and 16) the start of an app was watched: with `off` its screen stood still sooner than with `on`, and with factors of 10 much later.
- When another device takes over the serial while the command runs, for example another emulator on the same port, stateset does not notice it.

## Setting the dark mode

`stateset dark-mode MODE` sets the dark mode of the selected device. It needs Android 10 (API 29) or newer. Any other value is a usage error (exit 2) before the adb server is contacted.

| `MODE` | Meaning | From |
| --- | --- | --- |
| `on` | dark | Android 10 (API 29) |
| `off` | light | Android 10 (API 29) |
| `auto` | dark from sunset to sunrise | Android 10 (API 29) |
| `schedule` | dark between the two times that are set on the device | Android 11 (API 30) |
| `bedtime` | dark during the bedtime that is set on the device | Android 13 (API 33) |

`schedule` and `bedtime` are there so that a device that had them before can be put back. The times themselves are not changed.

```console
$ stateset -s emulator-5554 dark-mode on
dark-mode: off -> on
to put it back: stateset -s emulator-5554 --adb-server tcp:127.0.0.1:5037 dark-mode off
$ stateset -s emulator-5554 dark-mode on
dark-mode: on (no change)
```

The dark mode stays until somebody changes it. The command that puts it back is built as for [`rotation`](#setting-the-rotation).

With `--json` the result is `{"schema": "uiprobe.action/1", "action": "dark-mode", "before": "off", "after": "on", "changed": true, "device": {"serial": "emulator-5554"}}`. `before` and `after` are values of the table above. `changed` is `false` when the device already had the one asked for.

### What dark-mode reads and sends

1. **Read** the API level and the present dark mode in one request:

   `getprop ro.build.version.sdk; echo uiprobe-exit:$?; cmd uimode night; echo uiprobe-exit:$?`

   Below API 29, or when this Android does not have `MODE`, it stops here. Otherwise both commands must end with exit status 0, and the second must print one line, `Night mode: ` and a word of the table below that this API level has. Anything else stops here too, and nothing that changes the device is sent.

2. **Compare.** When the dark mode is already the one asked for, no change is sent.
3. **Change**, in one request that is sent once and never resent, with Android's word for `MODE`:

   `cmd uimode night WORD; echo uiprobe-exit:$?`

4. **Read again** with the request of step 1. The dark mode must be the one asked for, and the API level the same as before. Android reports success also when it refused the change, so this read decides.

| `MODE` | Android's `WORD` |
| --- | --- |
| `on` | `yes` |
| `off` | `no` |
| `auto` | `auto` |
| `schedule` | `custom` on API 30 to 32, `custom_schedule` from API 33 |
| `bedtime` | `custom_bedtime` |

### Errors of dark-mode

It exits with 18 (`state_failed`, `details.state` `dark-mode`) in these cases:

| `details.reason` | Meaning | Extra details |
| --- | --- | --- |
| `unsupported` | This Android does not have the dark mode or the value asked for. Nothing that changes the device was sent. | `api_level` |
| `unreadable_before` | The dark mode could not be read. Nothing that changes the device was sent. | `output` |
| `unreadable_after` | The change was sent, and the dark mode could not be read after it. The device may have changed. | `before`, `output` |
| `not_changed` | The change was sent, and the dark mode read after it is not the one asked for, or a device of another API level answered with a dark mode that can be read. | `before`, `after`; `output` when the change did not report success. For another API level instead of `output`: `before_api_level`, `after_api_level` |

`before`, `after` and `output` are as in [Errors of rotation](#errors-of-rotation), with the values of `MODE`.

Connection and device errors keep their own codes. When one came while or after the change was sent, the message goes on with `; the dark mode may have changed` and what it was at first, and `details` also hold `state` `dark-mode`, `before` and `may_have_changed` `true`. Without `may_have_changed`, no change was sent.

### Limits of dark-mode

- Exit 0 means that the setting read is the one asked for, not that the screen is dark or light. An app that has no dark look stays light.
- While battery saver is on, the device stays dark also with `off`.
- With `auto`, `schedule` and `bedtime`, Android can wait with the new look until the screen is off.
- An app that is open can build its screen anew when the look changes.
- Android 10 refuses the change until the device's first setup is finished (`not_changed`).
- Cars are not meant: Android may not keep the setting there.
- When another device takes over the serial while the command runs, for example another emulator on the same port, stateset notices it only by another API level.
- It was tried on emulators (Android 16 and 17, and the refusal on 7.0) and on a Samsung phone (Android 17). What holds for Android 10 to 15 was read from Android's source.

## Setting the font size

`stateset font-size SIZE` sets the font size of the selected device. `SIZE` is the factor to the normal size: a plain decimal number from 0.25 to 5.0, the range that newer Android versions take, with at most 32 characters. When it has a decimal point, a digit stands on each side. `1.0` is the normal size. Anything else is a usage error (exit 2) before the adb server is contacted:

```console
$ stateset -s emulator-5554 font-size 1.3
font-size: 1.0 -> 1.3
to put it back: stateset -s emulator-5554 --adb-server tcp:127.0.0.1:5037 font-size 1.0
$ stateset -s emulator-5554 font-size 1.3
font-size: 1.3 (no change)
$ stateset -s emulator-5554 font-size 9
stateset: error: SIZE needs a plain decimal number from 0.25 to 5.0 (at most 32 characters), not '9'
```

Android's own Settings app offers less: 0.85 to 1.3 on Android 7.0 and 10, 0.85 to 2.0 from Android 14. Very large or small values can make the device hard to use; the printed command puts the old one back.

The font size stays until somebody changes it. The command that puts it back is built as for [`rotation`](#setting-the-rotation).

With `--json` the result is `{"schema": "uiprobe.action/1", "action": "font-size", "before": 1.0, "after": 1.3, "changed": true, "device": {"serial": "emulator-5554"}}`. `before` and `after` are numbers. `changed` is `false` when the device already had the size asked for.

### What font-size reads and sends

1. **Read** the setting:

   `settings get system font_scale; echo uiprobe-exit:$?`

   It must print one plain decimal number from 0.25 to 5.0 with at most 32 characters, or `null` (not set, which Android takes as 1.0), with exit status 0. Anything else stops here, and nothing that changes the device is sent.

2. **Compare.** When the font size is already the one asked for, no change is sent. Android keeps it as a 32-bit float, about seven digits: `1.123456789` becomes `1.1234568`. Sizes that are the same one count as the same.
3. **Change**, in one request that is sent once and never resent:

   `settings put system font_scale SIZE; echo uiprobe-exit:$?`

4. **Read again** with the request of step 1, one second later. The font size must be the one asked for.

When Android has applied a new font size, it writes the setting once more by itself. That would overwrite a change sent in between, so stateset waits the second of step 4.

### Errors of font-size

It exits with 18 (`state_failed`, `details.state` `font-size`) in these cases:

| `details.reason` | Meaning | Extra details |
| --- | --- | --- |
| `unreadable_before` | The font size could not be read. Nothing that changes the device was sent. | `output` |
| `unreadable_after` | The change was sent, and the font size could not be read after it. The device may have changed. | `before`, `before_settings`, `output` |
| `not_changed` | The change was sent, and the font size read after it is not the one asked for, or the setting is gone. At the end of a `with` block in Python also: the setting reads 1.0, but its deletion was not confirmed. | `before`, `before_settings`, `after`, `after_settings`; `output` unless the change printed nothing or only `uiprobe-exit:0` |

`before` and `after` are numbers, 1.0 when the setting is not set. `before_settings` and `after_settings` hold `font_scale` as a number, `null` when not set. `output` is as in [Errors of rotation](#errors-of-rotation).

Connection and device errors keep their own codes. When one came while or after the change was sent, the message goes on with `; the font size may have changed` and what it was at first, and `details` also hold `state` `font-size`, `before`, `before_settings` and `may_have_changed` `true`. Without `may_have_changed`, no change was sent.

### Limits of font-size

- Exit 0 means that the setting read is the one asked for, not that each text has that size. An app can choose its own text sizes, and from Android 14 on large text grows less than small text.
- An app that is open can build its screen anew when the font size changes.
- Android also saves the present list of languages in the setting `system_locales`. The language stays; only a list that somebody had written there for the next restart is lost.
- On a device where the font size was never set, the printed command leaves the setting at 1.0, which looks the same.
- Android 7.0 also takes a size outside 0.25 to 5.0 (seen with 9 on an emulator; 16 and 17 refuse it). When another program wrote such a size, stateset cannot read it (`unreadable_before`) and does not change it; `adb -s SERIAL shell settings put system font_scale 1.0` does, with the serial of that device and through the same adb server.
- It was tried on emulators (Android 7.0, 16 and 17), not on a phone.
- When you stopped a change with an interrupt, or its reply was lost, Android may still write the setting once more. Leave a second before you set the font size again.
- When another device takes over the serial while the command runs, for example another emulator on the same port, stateset does not notice it.

## Setting the rotation

`stateset rotation ROTATION` fixes the screen of the selected device at one of four positions, or lets it follow the device again. Any other value is a usage error (exit 2) before the adb server is contacted.

| `ROTATION` | Meaning |
| --- | --- |
| `portrait` | fixed upright, as seen on the device |
| `landscape` | fixed wide, as seen on the device |
| `reverse-portrait` | fixed upside down from `portrait` |
| `reverse-landscape` | fixed upside down from `landscape` |
| `auto` | the screen follows how the device is held |

The two reverse values are there so that a device that stood so before can be put back.

```console
$ stateset -s emulator-5554 rotation landscape
rotation: auto -> landscape
to put it back: stateset -s emulator-5554 --adb-server tcp:127.0.0.1:5037 rotation auto
$ stateset -s emulator-5554 rotation auto
rotation: landscape -> auto
to put it back: stateset -s emulator-5554 --adb-server tcp:127.0.0.1:5037 rotation landscape
$ stateset -s emulator-5554 rotation auto
rotation: auto (no change)
```

The rotation stays until somebody changes it. After a change, the text output names the command that puts it back, with the serial of the device, the address of the adb server that was used, and `--no-start-server` when you gave it. `--adb` is not repeated, and a command that names the address does not start a server, so one has to be running.

With `--json` the result is `{"schema": "uiprobe.action/1", "action": "rotation", "before": "auto", "after": "landscape", "changed": true, "device": {"serial": "emulator-5554"}}`. `before` and `after` are values of the table above. `changed` is `false` when the device already had the rotation asked for.

### What rotation reads and sends

Android keeps the rotation in two system settings. With `accelerometer_rotation` 1 the screen follows the device; with 0 it is fixed at the number in `user_rotation` (0 to 3, quarter turns from the display's natural position).

1. **Read** both settings, with the display's size before and after them, in one request:

   `wm size; echo uiprobe-exit:$?; settings get system accelerometer_rotation; echo uiprobe-exit:$?; settings get system user_rotation; echo uiprobe-exit:$?; wm size; echo uiprobe-exit:$?`

   Every command must end with exit status 0. `accelerometer_rotation` must read `0`, `1` or `null`, and `user_rotation` `0` to `3` or `null`. `null` means not set, which Android takes as 0. `wm size` must print a `Physical size:` line, an `Override size:` line or both; the override size counts when there is one. Both times it must print the same: otherwise the device may have been folded during the read, and a foldable keeps the settings for each posture. Anything else stops here, and nothing that changes the device is sent.

2. **Compare.** When the rotation is already the one asked for, no change is sent.
3. **Change**, in one request that is sent once and never resent. For a fixed rotation, with its number `N`:

   `settings put system user_rotation N && settings put system accelerometer_rotation 0; echo uiprobe-exit:$?`

   For `auto`, which leaves `user_rotation` as it is:

   `settings put system accelerometer_rotation 1; echo uiprobe-exit:$?`

4. **Read again** with the request of step 1, one second after the change when it wrote 0 into `user_rotation` ([why](#limits-of-rotation)). The rotation read must be the one asked for, and for a fixed rotation both settings must be the ones written. The display must be the same as in step 1: the same physical size (the override size when only that is printed), and still upright or still wide.

The number for a fixed rotation depends on whether the display is wide in its natural position (its width is larger than its height):

| `ROTATION` | upright display (a phone) | wide display (a tablet built wide) |
| --- | --- | --- |
| `portrait` | 0 | 3 |
| `landscape` | 1 | 0 |
| `reverse-portrait` | 2 | 1 |
| `reverse-landscape` | 3 | 2 |

### Errors of rotation

It exits with 18 (`state_failed`, `details.state` `rotation`) in these cases:

| `details.reason` | Meaning | Extra details |
| --- | --- | --- |
| `unreadable_before` | The rotation could not be read. Nothing that changes the device was sent. | `output` |
| `unreadable_after` | The change was sent, and the rotation could not be read after it. The device may have changed. | `before`, `before_settings`, `output` |
| `not_changed` | The change was sent, and the rotation or its settings read after it are not the ones asked for, or the display is another one, as after folding a device. A part of it may have changed. | `before`, `before_settings`, `after`, `after_settings`; `output` unless the change printed nothing or only `uiprobe-exit:0` |

- `before` and `after` are one of `portrait`, `landscape`, `reverse-portrait`, `reverse-landscape` and `auto`.
- `before_settings` and `after_settings` hold `accelerometer_rotation` and `user_rotation` as numbers, `null` when not set.
- `output` is the start of the reply, without the space around it, cut to 200 characters and escaped. It is missing when the reply is blank. The reply is that of the read, or for `not_changed` that of the change.

Connection and device errors keep their own codes. When it came while or after the change was sent, the message goes on with `; the rotation may have changed` and what it was at first, and `details` also hold `state` `rotation`, `before`, `before_settings` and `may_have_changed` `true`. Without `may_have_changed`, no change was sent.

### Limits of rotation

- Exit 0 means that the settings read are the ones asked for, not that the screen turned. An app that fixes its own rotation does not turn.
- Cars and TVs may ignore the settings.
- From Android 16, large screens may ignore the orientation that an app fixes.
- Only the first display is meant.
- A foldable keeps the rotation for each posture (seen on an emulator with Android 17). A change reaches only the present posture, and folding or unfolding applies what holds for the other one. Set the rotation again after folding or unfolding, and put it back in each posture in which you changed it.
- stateset sees that a device was folded or unfolded by the size of the display, and only when it reads. A device that was folded and unfolded again between two reads is not noticed, and a change sent just then may have reached the other posture.
- Android can write 0 into `user_rotation` once more by itself, shortly after it was set to 0 or deleted (seen on emulators, with Android 16 and on a foldable with 17, up to about 0.7 seconds later). That overwrites a change sent in between. So stateset waits one second after it has written 0 there or deleted a setting, and reads only then. It cannot do this for 0 that somebody else wrote: when another program did so right before, the change can be lost, although exit 0 was right when the settings were read.
- When you stopped a change with an interrupt, or its reply was lost, that second may not be over. Leave a second before you set the rotation again.
- Going back to `auto` does not put back the number that `user_rotation` held before.
- `landscape` and `reverse-landscape` (on a wide display `portrait` and `reverse-portrait`) follow Android's default for the numbers 1 and 3. A device can be configured with the two swapped.
- It was tried on emulators (Android 7.0, 16, 17 and a foldable with 17) and on a Samsung phone (Android 17), not on a tablet that is built wide, or an app that fixes its rotation.

## Making the device vibrate

`stateset vibrate [--ms N]` makes the selected device vibrate once, for example to find which phone it is. `--ms` is how long, a plain decimal integer from 1 to 5000 (default 500; leading zeros are allowed, so `000001` is 1); anything else is a usage error (exit 2) before the adb server is contacted. When `--ms` is given more than once, every value is checked and the last one is used. API 26 to 28 accept at most 200 ms, so there the default is refused, and `--ms 200` or less must be given.

```console
$ stateset vibrate
sent a 500 ms vibration (API 36): cmd vibrator_manager synced -B -d uiprobe oneshot 500
$ stateset -s emulator-5554 vibrate --ms 2000
sent a 2000 ms vibration (API 36): cmd vibrator_manager synced -B -d uiprobe oneshot 2000
```

**This is a device send of its own kind.** It is not input to the screen: no app receives it and the app in front does not matter. A crawl of [uicrawl](https://github.com/NekoBend/uicrawl) sends it only when you ask.

stateset sends one shell request, once, and never resends it, not even after a lost connection. In it the device reads its own API level and runs at most one vibrate command chosen by that level. For 500 ms the request is exactly this (one line):

```sh
nl=$(echo; echo .); nl=${nl%.}; sdk=$(getprop ro.build.version.sdk 2>/dev/null; echo ".$?"); case "$sdk" in *"$nl.0") sdk=${sdk%"$nl.0"};; *) sdk=;; esac; case "$sdk" in 2[6-8]) echo uiprobe-api:$sdk; echo uiprobe-vibrate:duration_over_limit;; 29|30) echo uiprobe-api:$sdk; cmd vibrator vibrate 500 com.android.shell; echo uiprobe-exit:$?;; 3[12]) echo uiprobe-api:$sdk; cmd vibrator_manager synced -d uiprobe oneshot 500; echo uiprobe-exit:$?;; 3[3-9]|[4-9][0-9]|[1-9][0-9][0-9]) echo uiprobe-api:$sdk; cmd vibrator_manager synced -B -d uiprobe oneshot 500; echo uiprobe-exit:$?;; [0-9]|1[0-9]|2[0-5]) echo uiprobe-api:$sdk; echo uiprobe-vibrate:unsupported;; *) echo uiprobe-vibrate:unknown_api;; esac
```

| API level | What the request runs (500 ms) |
| --- | --- |
| 0 to 25 | no vibrate command; it prints `uiprobe-api:LEVEL`, then `uiprobe-vibrate:unsupported` |
| 26 to 28 | no vibrate command, because these levels accept at most 200 ms; it prints `uiprobe-api:LEVEL`, then `uiprobe-vibrate:duration_over_limit`. For 200 ms or less: `cmd vibrator vibrate MS com.android.shell` |
| 29 and 30 | `cmd vibrator vibrate 500 com.android.shell` |
| 31 and 32 | `cmd vibrator_manager synced -d uiprobe oneshot 500` |
| 33 to 999 | `cmd vibrator_manager synced -B -d uiprobe oneshot 500` |
| anything else | no vibrate command; it prints only `uiprobe-vibrate:unknown_api` |

The level is used only when `getprop` exits with 0 and its output ends in a line feed; it is then the text `getprop` printed, exactly, less that one line feed. This holds for the property's text as Android prints it: command substitution drops NUL bytes, so a value with a NUL byte is read without it. `getprop`'s error output is discarded (`2>/dev/null`): the adb `shell:` service that uiprobe uses sends a command's error output in the same stream as its output, so the message of a failing `getprop` would otherwise end up in the reply. A command substitution such as `$(getprop ...)` would drop every trailing line feed and hide the exit status, so the request adds `.` and `getprop`'s exit status after the output (`echo ".$?"`) and keeps the value only when it ends in a line feed, `.` and `0` (`$nl.0`, with `$nl` made from `echo` the same way), removing those three characters; anything else empties it. The level must then be a number from 0 to 999 written as Android writes it: no leading zero (`036` is not 36), no sign, no space, and nothing else on the line. A `getprop` that fails, even after printing a number, output without a final line feed, a value followed by a second line feed, or one with a carriage return, takes the last row. A level row's commands print `uiprobe-api:LEVEL` first and `uiprobe-exit:STATUS` after the vibrate command.

Because the level is read in the same request that vibrates, the level that chose the command is the level of the device that runs it, whichever device is behind the serial at that moment; a level read earlier is not used. From Python, on a pinned `Device`, the request is held to the rule of an input: it goes out only on the proven transport.

The forms follow the help text each service printed on emulators at API 24, 26, 28, 30, 31, 33, 35, 36 and 37: on API 24, `cmd vibrator` printed `No shell command implementation.`; API 26 to 30 had `vibrate duration [description]`; from API 31 the `vibrator` service was gone and `vibrator_manager` offered `synced [options] <effect>...` with the effect `oneshot <duration>` and the option `-d <description>`; `-B` ("Run in the background; without this option the shell cmd will block until the vibration has completed") is listed from API 33. API 25, 27, 29, 32 and 34 were not captured. The request ran on emulators at API 24, 26, 28, 30, 31, 33, 36 and 37. On API 26 and 28 the earlier request, which had no limit check and sent the default 500 ms, was refused with `java.lang.IllegalArgumentException: maximum duration is 200` (exit status 255) and nothing vibrated; that led to the 200 ms limit check described below. With the check, 500 ms was refused by stateset (`duration_over_limit`) and 200 ms ran on both. The request was not run at API 25, 27, 29, 32, 34 and 35. Its case statement was also checked with `dash` (as `sh`), `bash` and `bash --posix` on a computer, with a stand-in `getprop` and `cmd`; the test suite runs it with the computer's `/bin/sh` (not on Windows).

On API 31 and later `uiprobe` is the description the device records with the vibration (`-d uiprobe`). On API 26 to 30 the request passes `com.android.shell`, the shell's own package name, instead: the `vibrator` service uses that argument as the package name for its app-op check. On an API 30 emulator, `uiprobe` in its place failed that check (a `SecurityException` in the log) and the vibration was dropped, still with exit status 0; `com.android.shell` was accepted.

API 26, 27 and 28 accept at most 200 ms: their `vibrator` service throws `IllegalArgumentException: maximum duration is 200` for a longer duration, and 200 itself is accepted. So for more than 200 ms the request runs no vibrate command on these levels, and stateset refuses instead of shortening the vibration. The default of 500 ms is refused there; give `--ms 200` or less. This was seen on API 26 and 28 emulators; API 27 was read from the Android source and not checked on an emulator. API 29 and 30 have no such limit, and none is assumed for later levels.

On API 27 to 30, when the request runs `cmd vibrator` (on API 27 and 28 only for 200 ms or less; for more the result is `duration_over_limit` and the service is not asked), while Do Not Disturb is on, the `vibrator` service prints a line that starts with `Ignoring because device is on DND mode` and skips the vibration, with exit status 0 (from the Android source; not checked on an emulator). The reply then has that line between `uiprobe-api:LEVEL` and `uiprobe-exit:0`, so stateset reports `unexpected_output` (exit 14) with the line in `details.output`.

Whether the device's vibrator service accepts the request depends on the Android version (from the Android source and the emulator checks):

- API 35 and later, and API 34 from its QPR2 update: the service accepts it even when the shell is in the background. Seen on API 36 and 37 emulators, where the service recorded the vibration as finished.
- API 31 to 33, and API 34 before QPR2: the service often ignores it, because the shell counts as a background process. On an API 33 emulator it logged `Ignoring incoming vibration as process with uid= 2000 is background` for every request. Exit 0 cannot tell.
- API 26 to 30: accepted with `com.android.shell`, as above, up to 200 ms on API 26 to 28. Seen accepted on an API 30 emulator.

Emulators have no vibrator, so a real vibration was not observed at any level. Samsung (One UI) devices are unchecked.

stateset never requests force (`-f`, which the help text describes as ignoring Do Not Disturb). The device's settings and policy, such as silent mode, Do Not Disturb or the vibration intensity, decide whether it vibrates and can suppress the vibration while the command still reports success. **Exit 0 does not prove that the device vibrated**: it means the reply was exactly two complete lines, each ending in a line feed (or a carriage return and a line feed), `uiprobe-api:LEVEL` and `uiprobe-exit:0`: the device named its level and the vibrate command reported exit status 0 and printed nothing else. An emulator has no physical vibrator.

It exits with 14 (`input_failed`, `details.command` `vibrate`, `details.duration_ms`) in these cases:

| `details.reason` | Meaning |
| --- | --- |
| `unsupported_api_level` | The device is below API 26 (`details.api_level`). Message, here for API 24: `vibrate needs Android API 26 or later and this device has API 24; no vibration command ran`. The request ran, but no vibrate command. |
| `duration_over_limit` | The device is at API 26 to 28 and more than 200 ms was asked (`details.api_level`, `details.max_duration_ms` 200). Message, here for API 26 and 500 ms: `Android API 26 accepts at most 200 ms for a shell vibration and 500 ms was asked; no vibration command ran`. The request ran, but no vibrate command. |
| `api_level_unknown` | The device's value is not a number from 0 to 999 as described above. Message: `the device's API level could not be read as a number; no vibration command ran`. The request ran, but no vibrate command. |
| `exit_status` | The vibrate command reported an exit status other than 0 (`details.exit_status`): the last line of the reply is `uiprobe-exit:N`, with N from 1 to 255 written without leading zeros. Lines before it, such as the service's message and empty lines, go into `details.output`. Message: `the vibrate command failed on the device with exit status N`. A missing service ends here, with exit status 20 on the emulators measured. |
| `no_exit_status` | Nothing followed the level line, or the reply was cut before its last line feed (`uiprobe-exit:0` with nothing or a lone carriage return after it included). For example, at API 28 and 200 ms, `uiprobe-api:28` and a line feed, then `uiprobe-exit:0` with no line feed after it, gives `no_exit_status` with `details.api_level` 28: the vibrate command ran, and its exit status line was cut. Message: `the device did not report an exit status for the vibrate command`. |
| `unexpected_output` | The vibrate command printed another line, an empty line included, before `uiprobe-exit:0`; the last line is not `uiprobe-exit:N` with N from 0 to 255 written without leading zeros (an empty last line, `uiprobe-exit:256` or `uiprobe-exit:0` followed by a carriage return included); the reply is over 65536 characters (the reply is read in full and its length is checked before it is split into lines, and a reply this long is never split: there is no `details.api_level`, and `details.output` holds up to 200 characters from the reply's first 400, with blank space at both ends removed, and is absent when those 400 are blank; a reply over 64 MiB (67108864 bytes) never gets here, because adb's transport refuses it first as an adb error, exit 10, `adb_error`, `output from the device is larger than 67108864 bytes`); or the reply does not have the request's shape at all (it does not start with `uiprobe-api:` and a level written as above, or the line after a level below 26 is not `uiprobe-vibrate:unsupported`, or the line after a level from 26 to 28 is not `uiprobe-vibrate:duration_over_limit` when more than 200 ms was asked). For example, at API 28 and 500 ms, `uiprobe-api:28` and a line feed, then `uiprobe-vibrate:duration_over_limit` with no line feed after it, gives `unexpected_output` without `details.api_level`: no vibrate command could run, but the reply is not the complete refusal. Message: `the vibrate command printed a line other than the exit status marker`. |

For the last three, `details.api_level` is there only when the reply starts with the line of a level from 26 to 999 at which the request runs a vibrate command (on API 26 to 28 only for 200 ms or less), so one may have run; `details.output` is there only when the device printed text that is not blank (cut to 200 characters); and the device may have vibrated. The reply is split into lines once, at line feeds, with one carriage return removed from each line end: a line that still ends with a carriage return after that is read as it is, so it never counts as the exit status marker. A request the adb server refuses, or a connection error that adb reports (a reset, for example), is an adb error instead and exits with its own code, as for any other command: for example 10 (`adb_error`). A connection that ends in an orderly way (end of stream) after part of the reply is not an error to adb: stateset reads what arrived and judges it like any reply. A part that does not form a valid reply exits with 14, usually `no_exit_status`; a part that happens to form one, for example when the service's own output ends in a complete line `uiprobe-exit:0`, is read as that reply. Exit 14 therefore does not prove that the device completed the request. After either kind of break the device may have vibrated. The read timeout of the request is the duration in seconds plus 10 seconds.

With `--json` the result is `{"schema": "uiprobe.action/1", "action": "vibrate", "duration_ms": 500, "api_level": 36, "command": "cmd vibrator_manager synced -B -d uiprobe oneshot 500", "device": {"serial": "emulator-5554"}}`; `api_level` is the level the device named in the request and `command` the vibrate command it ran, without the marker.
