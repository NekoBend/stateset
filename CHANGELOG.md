# Changelog

All notable changes to stateset are listed here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/). No version is tagged yet,
so the entries name commits of `main`. While stateset is in alpha, any version may
change the API.

## [Unreleased]

### Security

- **Another app on the device could have replaced the clipboard helper before it
  started.** Only `uidrive type --via clipboard` uses this helper. `stateset launch`
  and `stateset vibrate` never did.

  | Package | Has the weakness | Is safe |
  | --- | --- | --- |
  | stateset | every commit before `369c753` | from `369c753` ([#3], [#4]) |
  | uidrive | every commit before `8b34d4e` | from `8b34d4e` |
  | uiprobe | from 2026-12-08 (`8258ac0`) to before `c30b642`, while it contained that command | from `c30b642`, which no longer contains it |

  - **What was wrong:** the helper's file was sent to a fixed place on the device,
    and a second request started it. The device let every app write to that file
    (seen on emulators with API 24, 36 and 37).
  - **What could happen:** an app that changed the file at the right moment would
    have had its own code run as the shell user, who may do more than an app, and
    could have read the text to be pasted. This was found by looking at the rights
    of the file. It was not tried with an app, and no case is known.
  - **What to do:** install [uidrive](https://github.com/NekoBend/uidrive#installation)
    anew: with pip in a new environment, with `uv tool` after uninstalling uidrive
    and an older uiprobe. The snapshots share one version number, so an upgrade
    alone can leave the old ones in place. Until then, do not use `--via clipboard`.
  - **What it does now:** one command writes a new file that only the shell user can
    open, and starts it. Compiled copies of an earlier run are removed first, and
    their folders are closed to other apps. When that fails, nothing starts.

### Changed

- adbwire is required at the tag of a version, now `v0.1.0a2` ([#6]).
- With the newer uiprobe, each dump of the screen has a folder of its own on the
  device that only the shell user can enter ([#6]).
- The README is shorter; its details are on the pages under [docs](docs) ([#5]).

[Unreleased]: https://github.com/NekoBend/stateset/commits/main
[#3]: https://github.com/NekoBend/stateset/pull/3
[#4]: https://github.com/NekoBend/stateset/pull/4
[#5]: https://github.com/NekoBend/stateset/pull/5
[#6]: https://github.com/NekoBend/stateset/pull/6
