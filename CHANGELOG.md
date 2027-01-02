# Changelog

All notable changes to stateset are listed here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/). No version is tagged yet,
so the entries name commits of `main`. While stateset is in alpha, any version may
change the API.

## [Unreleased]

### Security

- **Another app on the device could have changed the clipboard helper before it
  started.** The helper is used only to paste text through the device clipboard:
  `uidrive type --via clipboard`, in older versions `uiprobe type --via clipboard`,
  and `Device.paste_text()` in Python. `stateset launch` and `stateset vibrate` do
  not use it.

  | Package | Affected | Complete fix |
  | --- | --- | --- |
  | stateset | commits before [`369c753`] | from [`369c753`]; the main part is in [`be3db4e`] |
  | uidrive | commits before [`8b34d4e`] | from [`8b34d4e`] |
  | uiprobe | from [`8258ac0`] (2026-12-08) to before [`c30b642`], while it held one or both commands | from [`c30b642`], which does not contain it |

  - **What was wrong:** the helper's file was sent to a fixed place on the device, and a
    second request started it. The transfer asked for mode 600, but on emulators with
    API 24, 36 and 37 the file had mode 666: by these rights, another app that knows
    the name could change it.
  - **What could happen:** an app that put its own code there in time could have run it
    as Android's shell user, who may do more than an app, and could have read the text
    to paste. A paste that ended with an error does not rule this out: the helper may
    have been started, and the text sent to it, before the error.
  - **What is known:** this was found on 2026-12-31 by looking at the rights of the file
    and, for API 36 and 37, at Android's access rules, which did not seem to prevent it.
    For API 24 only the rights of the file were looked at. It was not tried with an app.
  - **What to do:** install uidrive anew, by the steps for
    [an older version](https://github.com/NekoBend/uidrive/blob/main/docs/installation.md#installing-over-an-older-version).
    An upgrade alone can leave the old packages in place, because they share one
    version number. In place of `uiprobe type` and `uiprobe.Device.paste_text()`, use
    `uidrive type` and `uidrive.Device.paste_text()`. Until then, do not paste through
    the clipboard.
  - **What it does now:** one command writes a new file that only the shell user can
    open, and starts it. Before that, it takes the right to write on the folders of
    compiled copies from group and others, and removes the copies of an earlier run.
    When an old copy may be left or the file cannot be written, the helper does not
    start.

### Added

- `stateset animations` turns the animations of the device `off` or `on`, or sets its
  three factors, such as `1.0,0.5,1.0`.
- `Device.set_animations()`; used with `with`, it puts the three settings back at the
  end of the block.
- `stateset font-size` sets the font size, a factor from 0.25 to 5.0.
- `Device.set_font_size()`; used with `with`, it puts the setting back at the end of
  the block.
- `stateset dark-mode` sets the dark mode from Android 10 on: `on`, `off`, `auto`,
  `schedule` (from Android 11) or `bedtime` (from Android 13).
- `Device.set_dark_mode()`; used with `with`, it sets the old dark mode again at the
  end of the block.
- `stateset rotation` fixes the screen at `portrait`, `landscape`,
  `reverse-portrait` or `reverse-landscape`, or lets it follow the device (`auto`).
- `Device.set_rotation()`; used with `with`, it puts both rotation settings back at
  the end of the block.
- `StateFailedError` (`state_failed`, exit code 18), raised when the rotation, the dark
  mode, the font size or the animations cannot be read or are not changed as asked, or
  when the device's Android does not have the dark mode asked for.

### Changed

- Pasting through the clipboard holds its time limits more strictly: the helper's file
  is not sent once the paste is out of time, and the helper's word that its file is
  written or that the text is set ends the paste with an error when it is read too late,
  for example after the computer was suspended. Its word that the clipboard is cleared
  still counts then.
- adbwire is required at the tag of a version ([#6]), now `v0.1.0a3`. With it:
  - When the adb server refuses to select the device, this counts as a missing, offline
    or unauthorized device only when the text of the refusal begins like one. Another
    refusal that holds such a word somewhere is `adb_error` (exit 10).
  - A line of the device list that begins with a space, or with `(no serial number)` and
    no space behind it, is skipped. Only plain spaces separate the state and the values,
    so a device whose state holds other white space does not count as ready. No adb is
    known to print such lines.
  - The error of a request that is too long names its length and the limit.
- With the newer uiprobe, each dump of the screen has a folder of its own on the
  device that only the shell user can enter ([#6]).
- The README is shorter; its details are on the pages under [docs](docs) ([#5]).
- The help of `stateset launch` no longer says that `--restart` starts a fresh task:
  Android can bring back a screen that was open before.
- The tests also run on Python 3.15.

[Unreleased]: https://github.com/NekoBend/stateset/commits/main
[`369c753`]: https://github.com/NekoBend/stateset/commit/369c753e392eee29c09f77d1088983c8c5b97b0b
[`be3db4e`]: https://github.com/NekoBend/stateset/commit/be3db4e38ce6fa693378031cd3c7c63ac6145f15
[`8b34d4e`]: https://github.com/NekoBend/uidrive/commit/8b34d4e36dae269a9ce725304ab504538555a816
[`8258ac0`]: https://github.com/NekoBend/uiprobe/commit/8258ac03efbfcca130efe104505999ab271ea8ba
[`c30b642`]: https://github.com/NekoBend/uiprobe/commit/c30b6428c6f9ca881b51fdb48e15cc156665113b
[#5]: https://github.com/NekoBend/stateset/pull/5
[#6]: https://github.com/NekoBend/stateset/pull/6
