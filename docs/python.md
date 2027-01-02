# stateset from Python

`stateset.Device` is `uiprobe.Device` (every read, see [Python API](https://github.com/NekoBend/uiprobe/blob/main/docs/python.md)) plus starting and stopping an app, the animations, the dark mode, the font size, the rotation of the screen and the vibration.

- It is created with the same arguments as `uiprobe.Device`.
- It has no clipboard method: the clipboard helper is used only by `uidrive.Device.paste_text`.

| Method | What it does |
| --- | --- |
| [`launch`](#starting-an-app-launch) | Starts an app and returns once it is in front. |
| [`stop_app`](#stopping-an-app-stop_app) | Stops an app. |
| [`set_animations`](#turning-the-animations-off-set_animations) | Turns the animations of the device off or on. |
| [`set_dark_mode`](#setting-the-dark-mode-set_dark_mode) | Sets the dark mode of the device. |
| [`set_font_size`](#setting-the-font-size-set_font_size) | Sets the font size of the device. |
| [`set_rotation`](#setting-the-rotation-set_rotation) | Fixes the screen at a rotation, or lets it follow the device. |
| [`vibrate`](#making-the-device-vibrate-vibrate) | Makes the device vibrate once. |

## Starting an app: launch()

`Device.launch(package, *, restart=False, timeout=10.0)` starts an app and returns `None` once it is in front.

### Arguments of launch()

All arguments are checked before the adb server is contacted.

- `package`:
  - It must be a `str` (`TypeError` otherwise). A subclass is used as a plain `str` with the same text.
  - It must follow the Android package rule (`ValueError` otherwise; see [Launching an app](commands.md#launching-an-app)).
- `restart`: a bool (`TypeError` otherwise).
- `timeout`: an `int` or `float` (a subclass too) of seconds from 0 to 600.
  - Another type, a bool included, raises `TypeError`; a value outside the range raises `ValueError`.
  - The value checked and used is the one the base `int` or `float` type gives.

### Why launch() does not use monkey

- The previous version started apps with `monkey -p PACKAGE -c android.intent.category.LAUNCHER 1`.
- That command turned the device's auto-rotate setting on (`accelerometer_rotation` 0 to 1; seen on API 24 and API 36 emulators and a Samsung API 36 phone).
- `am start` does not change it: on an API 36 emulator no setting value changed across `launch`, `launch --restart` and a short crawl.
- `monkey` is never sent.

### What launch() sends, step by step

1. **Read the launcher activity.** This comes first, before every start. It is the same command as `Device.launcher_activity(package)` uses, and it is a read:

   `cmd package resolve-activity --brief -c android.intent.category.LAUNCHER PACKAGE; echo uiprobe-exit:$?`

   The output must be, in this order (empty lines and one carriage return at each line end are ignored):

   - zero or more lines like `priority=0 preferredOrder=0 match=0x108000 specificIndex=-1 isDefault=true`;
   - then exactly one line `PACKAGE/CLASS` of exactly that package. The class is made of dot-separated parts of ASCII letters, digits, `_` and `$`; it may start with `.`, at most 255 characters;
   - then `uiprobe-exit:0` last.

   Anything else (`No activity found`, another exit status, output cut short, another package, more lines) raises `LaunchFailedError` with reason `launcher_unreadable`, and nothing that changes the device is sent.

2. **Stop the app (only with `restart=True`).**

   `am force-stop --user current PACKAGE; echo uiprobe-exit:$?`

   - This stops the app. Unsaved state in the app is lost.
   - Nothing checks that it is still stopped when the start goes out. Which screen it then shows is up to it and to Android.
   - The command must print the line `uiprobe-exit:0` with its line feed (a carriage return before the line feed is allowed) as the last line that is not empty, and nothing else. Empty lines are ignored.
   - Otherwise the start is not sent. A status that is not 0 to 255, or a marker line cut before its line feed, is a failure.

3. **Read the launcher activity again (only with `restart=True`).** The launcher can change while the app stops. The start uses this second read.

   - When its reply does not hold a launcher activity in that shape, no start is sent and it raises `LaunchFailedError` (`launcher_unreadable`) with `force_stopped` `True` (stopped, not started).
   - Any other error of that read (a device error such as a timeout) is raised with `force_stopped` `True` added to its `details`.
   - So is the `DeviceNotFoundError` of a start that was not sent because the pinned device has to be proven again (`pin_not_proven`) or because its pin failed (`device_changed`: another device has its transport number, for example).

4. **Start the app.** This command is sent once, never resent:

   `am start -W --user current -a android.intent.action.MAIN -c android.intent.category.LAUNCHER -n PACKAGE/CLASS; echo uiprobe-exit:$?`

   The reply of `-W` may stay silent for `timeout` seconds (at least `stateset.START_MIN_WAIT`, 1 second). What the reply must hold is listed under [What counts as success for launch()](#what-counts-as-success-for-launch).

5. **Wait for the app to come to the front.**

   - It reads `device.foreground()` about every 0.5 seconds, at least once, until it equals `package`.
   - No read starts after `timeout` seconds. This bounds when the last read may start, not the whole wait: a read that started in time still counts, and a pause can end late.

### What counts as success for launch()

The reply to `am start` is checked after one CR at each line end is cut, with empty lines ignored. It requires:

- no control character;
- no line starting with `Error` (API 24 prints its errors with exit status 0);
- `uiprobe-exit:0` last;
- exactly one `Starting: Intent { act=android.intent.action.MAIN cat=[android.intent.category.LAUNCHER] cmp=PACKAGE/CLASS }` naming the component sent (short or full spelling);
- exactly one `Status: ok`;
- exactly one `Activity: PACKAGE/CLASS` of the same package (the class may differ from the one started);
- and besides these only, each at most once: one of the two captured `Warning:` lines, `LaunchState:`, `ThisTime:`, `TotalTime:`, `WaitTime:` and `Complete`, in their captured shapes ([Launching an app](commands.md#launching-an-app) lists them).

A reply whose `Activity:` line names another app is waited on in the same way (step 5): the launch succeeds when the app comes to the front in time.

### Errors of launch()

A launch that cannot be confirmed raises `LaunchFailedError` (`launch_failed`, exit code 15). Its `details` hold `package` and `reason`:

| reason | when | extra details |
| --- | --- | --- |
| `launcher_unreadable` | The reply does not hold a launcher activity in the shape of step 1. No stop and no start was sent, or, with `force_stopped` `True`, the app was force-stopped and not started. | `output`: the first line that is not blank, stripped, cut to 200 characters and escaped. `force_stopped` `True` only for the second read, after the stop. |
| `stop_failed` | The reply does not confirm the stop. The app may have been stopped all the same. The start was not sent. | `exit_status` when it is known and not 0; `output` when there is text to show. |
| `start_failed` | The reply holds no control character, and it has an `Error` line or ends with a non-zero status. The app may still have started. | `output`; `exit_status` when not 0. |
| `other_activity` | A reply that is a success in every other way names an activity of another app, or of the system owner `android` such as its chooser `android/com.android.internal.app.ResolverActivity`, and the app was still not in front after the wait. The app may still have started. | `output` and `activity`, both escaped. |
| `unexpected_output` | The reply holds a control character, or it is not as required in a way that no other row names. The app may still have started. | `output`: the line at fault or else the first line that is not blank, cut to 200 characters and escaped. |
| `start_timeout` | The start was sent, and reading its reply ran out of time (also when a part of the reply came). Whether the app started is unknown; it may still have started. | `timeout`: the silence allowed. |
| `not_in_front` | The reply is a success that names the package, but the app did not come to the front in time. The app may still have started. | `foreground` and `timeout`. |

Other errors:

| error | when |
| --- | --- |
| `TypeError` | `package` is not a `str`, `restart` is not a bool, or `timeout` is not an `int` or `float` (a bool is refused too). |
| `ValueError` | `package` does not follow the Android package rule, or `timeout` is outside 0 to 600. |
| `AdbServerUnavailableError` with `start_skipped` `in_launch` | The adb server is gone. |
| `AdbError` with `reason` `launch_interrupted` | A read of the app in front swallowed the error of a failed request (see [Requests and failures during launch()](#requests-and-failures-during-launch)). |
| `DeviceNotFoundError` with `pin_not_proven` or `device_changed` | Pinned device only (see step 3 and [launch() on a pinned device](#launch-on-a-pinned-device)). |

Other device errors, a timeout of any other request included, propagate unchanged, with two exceptions: the `force_stopped` detail of step 3, and an error that a read of the app in front swallowed, which becomes `launch_interrupted`.

### Requests and failures during launch()

- On a device that is not pinned (as `stateset launch` uses), each request selects the device by its serial.
- No request of a launch starts an adb server. It uses only the server that is there (`AdbServerUnavailableError` with `start_skipped` `in_launch` when it is gone).
- After its first request, a request that fails ends the launch at once, so nothing more is sent. It ends with the error of that request, or, when a read of the app in front swallowed it, with `AdbError` whose `reason` is `launch_interrupted`. Only on a pinned device can the wait that proves it again still send reads before the launch ends ([launch() on a pinned device](#launch-on-a-pinned-device)).

### launch() on a pinned device

A pinned device keeps its pin's rule.

- The launcher read of step 1 follows the rule of a request that changes the device:
  - It goes out only while the device needs no new proof (else `DeviceNotFoundError` with `pin_not_proven`, nothing sent).
  - When anything happens to the pin during it (`pin_epoch` moves), nothing more is sent (`pin_not_proven`).
- `launcher_activity` alone is an ordinary read.
- `launch_interrupted` also counts an identity read that failed (a device error) or gave a reply that cannot be read while a wait proves a renumbered transport again:
  - The wait itself goes on and may still prove the device.
  - An identity that was read and differs ends the pin at once, as before.
  - So such a launch fails even when the app came to the front, also when that read was its last. The reads of that wait were already sent; nothing that changes the device follows.

### Limits of launch()

- Accepted limit: if the device behind the serial is replaced between the launcher read and the start, the start uses the component read just before. It fails, or opens that component of the same package on the new device.
- On a pinned device the start is refused when a check sees that the device may have changed. This narrows the limit but does not rule it out (see [What the pin does not see](https://github.com/NekoBend/uiprobe/blob/main/docs/python.md#what-the-pin-does-not-see)).

## Stopping an app: stop_app()

`Device.stop_app(package)` stops an app and returns `None`. It is the first half of `launch(package, restart=True)`, for a caller that decides between the stop and the start. There is no command for it.

### Arguments of stop_app()

- `package` follows the rule of `launch` ([Arguments of launch()](#arguments-of-launch)). It is checked before the adb server is contacted.

### What stop_app() sends

1. This command is sent once, never resent:

   `am force-stop --user current PACKAGE; echo uiprobe-exit:$?`

No launcher activity is read, so it also stops an app that has none.

### What counts as success for stop_app()

- The device must report exit status 0 with no other output.
- What counts is the reply: a package that is not installed or not running is no error of its own. (On API 24 and API 36 emulators `am force-stop` printed nothing for such a package; that was measured before `--user current` was added.)

### Errors of stop_app()

| reason | when | extra details |
| --- | --- | --- |
| `stop_failed` (`LaunchFailedError`) | The device does not report exit status 0 with no other output. The app may have been stopped all the same. | `package`; `exit_status` when it is known and not 0; `output` when there is text to show. |

### stop_app() on a pinned device

It goes out only while the device is proven.

### Limits of stop_app()

- The app loses any state it has not saved.

## Turning the animations off: set_animations()

`Device.set_animations(animations)` turns the animations of the device off or on, checks the settings and returns a `stateset.AnimationsChange`:

- `before`: the value before: `"on"`, `"off"` or the three factors, such as `"1.0,0.5,1.0"`; a setting that was not there counts as 1.0.
- `after`: the value now, the one asked for, in the same form.
- `changed`: `False` when `before` was already the one asked for, so that no change was sent.

The settings stay until somebody changes them. With `with`, they are put back at the end of the block:

```python
from stateset import Device

device = Device("emulator-5554")
with device.set_animations("off"):
    print(device.dump().activity)
```

It is `stateset animations` (see [Turning the animations off](commands.md#turning-the-animations-off)), which has no `with` form.

### Arguments of set_animations()

- `animations` is a `str`: `"off"`, `"on"` or three factors with commas between them, for windows, for the change from one screen to another and for the animations of apps. Each is a plain decimal number from 0 to `stateset.MAX_ANIMATION_SCALE` (10), with at most 32 characters. It is written without needless zeros and with at least one digit behind the point: `01.50` as `1.5`, `2` as `2.0`.
- Another type raises `TypeError`, and another text raises `ValueError`, before the adb server is contacted.

The requests are listed in [What animations reads and sends](commands.md#what-animations-reads-and-sends).

### The end of an animations block

- The three settings are read, written back with the texts that they had, once, in one request, and read again, also when the block raised. One that was not there becomes 1.0: when a setting is deleted, Android goes on with the factor that it had.
- Nothing is read or sent when nothing had been changed (`changed` is `False`).
- When one of the settings no longer holds the text that `set_animations()` wrote (`0.0` for `off`, `1.0` for `on`), also when somebody wrote the same number in another way, all three are left as they are, and `StateFailedError` (`changed_meanwhile`) is raised. When one of them cannot be read, for example because it is no number, they are left too, with `unreadable_before`. A change by somebody else between that read and the change back is overwritten, because Android has no request that does both.
- When the block raised, its own error goes on, and an error of the putting back is added to it as a note, when its class takes one. Only a `KeyboardInterrupt`, or another exception that is no `Exception`, during the putting back comes first.
- When `set_animations()` itself raised, the block is not entered and nothing is put back.

### Errors of set_animations()

`StateFailedError` (code `state_failed`, exit code 18) has the reasons and details of [the command](commands.md#errors-of-animations), and one more at the end of a `with` block: `changed_meanwhile`, with `before` and `before_settings` (before the block) and `after` and `after_settings` (now). At the end of a block, `before` is always the value before the block. When the settings cannot be read there before the change back, the message goes on with `; the setting of the animations was not put back`, and `details` also hold `before` and `before_settings`.

`AdbError`, `AdbServerUnavailableError`, `DeviceNotFoundError`, `DeviceOfflineError` and `DeviceUnauthorizedError` are raised as by [`set_rotation()`](#errors-of-set_rotation). When one came while or after a change was sent, the message says that the setting of the animations may have changed, or may or may not have been put back, and `details` hold `may_have_changed` `True`.

On a pinned device the change and the putting back go out only on the proven transport. The limits are those of the command ([Limits of animations](commands.md#limits-of-animations)).

## Setting the dark mode: set_dark_mode()

`Device.set_dark_mode(mode)` sets the dark mode of the device, checks it and returns a `stateset.DarkModeChange`:

- `before`: the dark mode before.
- `after`: the dark mode now, the one asked for.
- `changed`: `False` when `before` was already the one asked for, so that no change was sent.

The dark mode stays until somebody changes it. With `with`, the old one is set again at the end of the block:

```python
from stateset import Device

device = Device("emulator-5554")
with device.set_dark_mode("on"):
    print(device.dump().activity)
```

It is `stateset dark-mode` (see [Setting the dark mode](commands.md#setting-the-dark-mode)), which has no `with` form.

### Arguments of set_dark_mode()

- `mode` is one of `stateset.DARK_MODES`: `on`, `off`, `auto`, `schedule` or `bedtime` ([what each means, and from which Android on](commands.md#setting-the-dark-mode)).
- A value that is not a `str` (`True` too) raises `TypeError`, and another text raises `ValueError`, before the adb server is contacted.

The requests are listed in [What dark-mode reads and sends](commands.md#what-dark-mode-reads-and-sends).

### The end of a dark mode block

- The dark mode is read, set to the old one, once, and read again, also when the block raised.
- Nothing is read or sent when nothing had been changed (`changed` is `False`).
- When the dark mode is no longer the one that `set_dark_mode()` left, or when a device of another API level answers with a dark mode that can be read, it is left as it is, and `StateFailedError` (`changed_meanwhile`) is raised. A change by somebody else between that read and the change back is overwritten, because Android has no request that does both.
- When the block raised, its own error goes on, and an error of the putting back is added to it as a note, when its class takes one. Only a `KeyboardInterrupt`, or another exception that is no `Exception`, during the putting back comes first.
- Another device that took over the serial in the block is noticed only by its API level: another one of the same level gets the change back when it has the dark mode that was set. A [pinned](https://github.com/NekoBend/uiprobe/blob/main/docs/python.md#what-the-pin-does-not-see) `Device` notices more.
- When `set_dark_mode()` itself raised, the block is not entered and nothing is put back.

### Errors of set_dark_mode()

`StateFailedError` (code `state_failed`, exit code 18) has the reasons and details of [the command](commands.md#errors-of-dark-mode), and one more at the end of a `with` block: `changed_meanwhile`, with `before` (before the block) and `after` (now), and for another API level also `before_api_level` and `after_api_level`. There, `before` is always the dark mode before the block. When it cannot be read there before the change back, the message goes on with `; the dark mode was not put back`, and `details` also hold `before`.

`AdbError`, `AdbServerUnavailableError`, `DeviceNotFoundError`, `DeviceOfflineError` and `DeviceUnauthorizedError` are raised as by [`set_rotation()`](#errors-of-set_rotation). When one came while or after a change was sent, the message says that the dark mode may have changed, or may or may not have been put back, and `details` hold `may_have_changed` `True`.

On a pinned device the change and the putting back go out only on the proven transport. The limits are those of the command ([Limits of dark-mode](commands.md#limits-of-dark-mode)).

## Setting the font size: set_font_size()

`Device.set_font_size(size)` sets the font size of the device, checks the setting and returns a `stateset.FontSizeChange`:

- `before`: the font size before, a `float`; 1.0 when it was not set.
- `after`: the font size now, the one asked for as Android keeps it: a 32-bit float, so `1.123456789` becomes `1.1234568`.
- `changed`: `False` when `before` was already the one asked for, so that no change was sent.

The font size stays until somebody changes it. With `with`, the setting is put back at the end of the block:

```python
from stateset import Device

device = Device("emulator-5554")
with device.set_font_size(1.3):
    print(device.dump().activity)
```

It is `stateset font-size` (see [Setting the font size](commands.md#setting-the-font-size)), which has no `with` form.

### Arguments of set_font_size()

- `size` is an `int` or a `float` from `stateset.MIN_FONT_SIZE` (0.25) to `stateset.MAX_FONT_SIZE` (5.0), the factor to the normal size.
- Another type (`bool` and `str` too) raises `TypeError`, and a number outside the range raises `ValueError`, before the adb server is contacted.

The requests are listed in [What font-size reads and sends](commands.md#what-font-size-reads-and-sends). Each change waits one second before it is read back, the putting back too.

### The end of a font size block

- The setting is read, written back as it was, once, and read again, also when the block raised. A setting that was not set is deleted again; Android can then write 1.0 into it by itself, which counts as put back when the device said that it deleted the setting.
- Nothing is read or sent when nothing had been changed (`changed` is `False`).
- When the font size is no longer the one that `set_font_size()` left, or the setting was deleted, it is left as it is, and `StateFailedError` (`changed_meanwhile`) is raised. A change by somebody else between that read and the change back is overwritten, because Android has no request that does both.
- When the block raised, its own error goes on, and an error of the putting back is added to it as a note, when its class takes one. Only a `KeyboardInterrupt`, or another exception that is no `Exception`, during the putting back comes first.
- When `set_font_size()` itself raised, the block is not entered and nothing is put back.
- The list of languages that Android saved in `system_locales` stays there.

### Errors of set_font_size()

`StateFailedError` (code `state_failed`, exit code 18) has the reasons and details of [the command](commands.md#errors-of-font-size), and one more at the end of a `with` block: `changed_meanwhile`, with `before` and `before_settings` (before the block) and `after` and `after_settings` (now). A setting with more than 32 characters counts as one that cannot be read. At the end of a block, `before` is always the font size before the block. When it cannot be read there before the change back, the message goes on with `; the font size was not put back`, and `details` also hold `before` and `before_settings`.

`AdbError`, `AdbServerUnavailableError`, `DeviceNotFoundError`, `DeviceOfflineError` and `DeviceUnauthorizedError` are raised as by [`set_rotation()`](#errors-of-set_rotation). When one came while or after a change was sent, the message says that the font size may have changed, or may or may not have been put back, and `details` hold `may_have_changed` `True`.

On a pinned device the change and the putting back go out only on the proven transport. The limits are those of the command ([Limits of font-size](commands.md#limits-of-font-size)).

## Setting the rotation: set_rotation()

`Device.set_rotation(rotation)` sets the rotation of the screen, checks the settings and returns a `stateset.RotationChange`:

- `before`: the rotation before.
- `after`: the rotation now, the one asked for.
- `changed`: `False` when `before` was already the rotation asked for, so that no change was sent.

The rotation stays until somebody changes it. With `with`, both settings are put back at the end of the block:

```python
from stateset import Device

device = Device("emulator-5554")
with device.set_rotation("landscape"):
    print(device.dump().activity)
```

It is `stateset rotation` (see [Setting the rotation](commands.md#setting-the-rotation)), which has no `with` form.

### Arguments of set_rotation()

- `rotation` is one of `stateset.ROTATIONS`: `portrait`, `landscape`, `reverse-portrait`, `reverse-landscape` or `auto` ([what each means](commands.md#setting-the-rotation)).
- A value that is not a `str` raises `TypeError`, and another text raises `ValueError`, before the adb server is contacted. A subclass of `str` is used as a plain `str` with the same text.

### What set_rotation() sends, step by step

The exact commands and the numbers are listed in [What rotation reads and sends](commands.md#what-rotation-reads-and-sends).

1. It reads `accelerometer_rotation` and `user_rotation` in one request, with `wm size` before and after them. When one of them cannot be read or the two sizes differ, nothing that changes the device is sent.
2. When the rotation is already the one asked for, nothing more is sent.
3. It sends the change in one request, once, never resent: the number in `user_rotation`, then 0 in `accelerometer_rotation`; for `auto` only 1 in `accelerometer_rotation`.
4. It reads again, one second after the change when it wrote 0 into `user_rotation` ([why](commands.md#limits-of-rotation)). The rotation read must be the one asked for, and for a fixed rotation both settings must be the ones written, on the same display.

### The end of a with block

- The settings are read, and both are written back as they were before, in one request that is sent once, also when the block raised. A setting that was not set is deleted again; Android may then write 0 into it by itself, which counts as put back when the device said that it deleted the setting. Then they are read again, one second later when `user_rotation` was set to 0 or a setting was deleted. So most blocks that began with `auto` or `portrait` end a second later than their change back.
- Nothing is read or sent when nothing had been changed (`changed` is `False`).
- The settings are left as they are when either of them is no longer what `set_rotation()` left, or when the display is another one, as after folding a device: its physical size differs, or it was upright and is wide, or the other way round. A size that was set with `wm size` in the block matters only when it turns an upright display into a wide one or back, or when `wm size` prints no physical size. Then `StateFailedError` (`changed_meanwhile`) is raised and no change is sent.
- The settings are read right before they are written. A change by somebody else between the two is overwritten, because Android has no request that does both. When the device is folded just then, the settings of the other posture may have been written; the read after it shows that, and `StateFailedError` (`not_changed`) is raised, unless the device was unfolded again by then.
- When the block raised, its own error goes on, and an error of the putting back is added to it as a note, when its class takes one. Only a `KeyboardInterrupt`, or another exception that is no `Exception`, during the putting back comes first.
- Android can write 0 into a setting shortly after it was deleted (seen with API 36 and on a foldable with API 37). So with one block inside another, the outer block can find a setting that was not set at first and now reads 0. That counts as changed, so the outer block leaves the settings as they are and raises.
- On a foldable, go back to the posture in which the block began before it ends: in another posture the settings are left as they are, and the error says so.
- When the first of these reads fails, no change is sent, and the message of the error says that the rotation was not put back and what it was.
- When `set_rotation()` itself raised, the block is not entered and nothing is put back.

### Errors of set_rotation()

`StateFailedError` has the code `state_failed` (exit code 18). Its `details` hold `state` (`rotation`) and `reason`:

| reason | when | extra details |
| --- | --- | --- |
| `unreadable_before` | The rotation could not be read before a change. Nothing that changes the device was sent. At the end of a `with` block the message goes on with `; the rotation was not put back`. | `output`; at the end of a `with` block also `before`, `before_settings` |
| `unreadable_after` | The change was sent, and the rotation could not be read after it. The device may have changed. | `before`, `before_settings`, `output` |
| `not_changed` | The change was sent, and the rotation or its settings read after it are not those asked for, or the display is another one, as after folding a device. A part of it may have changed. | `before`, `before_settings`, `after`, `after_settings`; `output` unless the change printed nothing or only `uiprobe-exit:0` |
| `changed_meanwhile` | End of a `with` block only: the settings are no longer those that were set, or the display is no longer the same. Nothing that changes the device was sent. | `before`, `before_settings` (before the block), `after`, `after_settings` (now) |

The values of these details are described in [Errors of rotation](commands.md#errors-of-rotation). At the end of a `with` block, `before` is always the rotation before the block: the one to be put back.

Other errors:

| error | when |
| --- | --- |
| `TypeError` | `rotation` is not a `str`. |
| `ValueError` | `rotation` is not one of `stateset.ROTATIONS`. |
| `AdbError` | The adb protocol or a command failed. |
| `AdbServerUnavailableError` | The adb server cannot be reached. |
| `DeviceNotFoundError` | The device is gone, or (pinned) it has to be proven again first. |
| `DeviceOfflineError` | The device is offline. |
| `DeviceUnauthorizedError` | The device has not authorized this computer. |

When one of the last five came while or after the change was sent, its message goes on with `; the rotation may have changed`, or `; the rotation may or may not have been put back` at the end of a `with` block, and what it was at first. `details` then also hold `state` `rotation`, `before`, `before_settings` and `may_have_changed` `True`. Without `may_have_changed`, no change was sent.

### set_rotation() on a pinned device

The reads are ordinary reads. The change, and the putting back, are requests that change the device: they go out only on the proven transport.

### Limits of set_rotation()

- It checks the settings, not the screen: an app that fixes its own rotation does not turn.
- The other limits are those of the command ([Limits of rotation](commands.md#limits-of-rotation)).

## Making the device vibrate: vibrate()

`Device.vibrate(ms=500)` makes the device vibrate once and returns a `stateset.VibrateResult`:

- `api_level`: the level the device named in the request.
- `command`: the vibrate command that ran, without its exit status marker, such as `cmd vibrator_manager synced -B -d uiprobe oneshot 500`.

It is `stateset vibrate` (see [Making the device vibrate](commands.md#making-the-device-vibrate)), a device send of its own kind, not input to the screen.

### Arguments of vibrate()

- `ms` is a plain `int` from 1 to `stateset.MAX_VIBRATE_MS` (5000; default `stateset.DEFAULT_VIBRATE_MS`, 500).
- Another type, a bool or another subclass of `int` included, raises `TypeError`, and a value outside the range raises `ValueError`, before the adb server is contacted.

### What vibrate() sends, step by step

It sends one shell request, once, never resent. In that request:

1. The device reads its own API level with `getprop`.
   - The level is used only when `getprop` exits with 0 and its output ends in a line feed.
   - It is then read exactly as the text `getprop` printed, less that one line feed (command substitution drops NUL bytes).
   - It must be a number from 0 to 999 without leading zeros.
   - A level read earlier with `api_level()` is not used.
2. The device runs at most one vibrate command, chosen by that level:

   | API level | command |
   | --- | --- |
   | 26 to 30 | `cmd vibrator vibrate MS com.android.shell` |
   | 31 and 32 | `cmd vibrator_manager synced -d uiprobe oneshot MS` |
   | 33 to 999 | `cmd vibrator_manager synced -B -d uiprobe oneshot MS` |

   On API 26 to 30 the service uses the argument `com.android.shell` as the package name for its app-op check, so it is the shell's own package name.
3. The command is followed by `echo uiprobe-exit:$?`.

### What counts as success for vibrate()

The reply must be exactly two complete lines: the level line and `uiprobe-exit:0`. "The level line" is here the complete first line `uiprobe-api:LEVEL` with a level from 26 to 999 at which the request runs a vibrate command (on API 26 to 28 only for 200 ms or less).

Anything else is a failure: a vibrate command that does not report success, output without the request's shape, an empty line, or a reply cut before its last line feed.

### Errors of vibrate()

Every `InputFailedError` has the `details` `command` (`vibrate`), `duration_ms` and `reason`.

When the reply is exactly the complete lines with which the request says that it ran no vibrate command, and nothing else:

| reason | when | extra details |
| --- | --- | --- |
| `unsupported_api_level` | The level is below `stateset.MIN_VIBRATE_API` (26). | `api_level` |
| `api_level_unknown` | The level is any other value that cannot be used (see step 1). | - |
| `duration_over_limit` | API 26 to 28 and `ms` is over 200. | `api_level`, `max_duration_ms` (200) |

For any other reply that does not count as success, the first row that fits counts. "The level line" is the one described under [What counts as success for vibrate()](#what-counts-as-success-for-vibrate).

| reason | when |
| --- | --- |
| `unexpected_output` | The reply is over 65536 characters. |
| `no_exit_status` | The reply is empty, or nothing follows the level line, or the reply starts with the level line and is cut before its last line feed. |
| `exit_status` | The reply starts with the level line, and its last line is `uiprobe-exit:N` with N from 1 to 255 written without leading zeros. `details` also hold `exit_status`, the N. |
| `unexpected_output` | Every other reply, also one that says that no vibrate command ran but is cut or has another line, an empty one included. |

With these reasons, `details` can also hold:

- `api_level`, only when the reply starts with the level line and is not over 65536 characters.
- `output`, only when there is text to show that is not blank: an excerpt of what the device printed, without the level line and the exit status marker of a reply that was understood. For a reply over 65536 characters it is only the reply's start.

[Making the device vibrate](commands.md#making-the-device-vibrate) has more on each of them.

Other errors:

| error | when |
| --- | --- |
| `TypeError` | `ms` is not a plain `int`. |
| `ValueError` | `ms` is outside the range. |
| `AdbError` (exit 10) | A reply over 64 MiB (67108864 bytes), refused first by adb's transport. |
| `AdbError` | A connection error that adb reports. |

A reply cut by an orderly end of the connection is judged by what arrived and mostly raises `InputFailedError` too. So that error does not prove that the device completed the request ([Making the device vibrate](commands.md#making-the-device-vibrate) has the details).

### vibrate() on a pinned device

The request is held to the rule of an input, a request that changes the device: on a pinned `Device` it goes out only on the proven transport.

### Limits of vibrate()

- API 26 to 28 accept at most 200 ms, so there the default is refused and `ms` must be 200 or less. This was read on API 26 and 28 emulators and, for API 27, from the Android source.
- It never requests force (`-f`).
- The device's settings and policy can suppress the vibration, so a return does not prove that the device vibrated.
- On API 31 to 33 and early API 34 the device's vibrator service often ignores the request because the shell counts as a background process. On API 35 and later, and API 34 from QPR2, it accepts it (see [Making the device vibrate](commands.md#making-the-device-vibrate)).
