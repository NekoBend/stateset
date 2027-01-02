# Development

With [uv](https://docs.astral.sh/uv/):

```sh
uv sync
uv run ruff check .
uv run ruff format --check .
uv run ty check
uv run pytest
```

CI runs these checks and the tests on Linux and Windows with Python 3.12 to 3.15. It also tries the free-threaded builds 3.14t and 3.15t: when their tests fail, the run shows a warning and does not fail. On both systems it also builds the wheel with Python 3.12, installs it outside the checkout, imports every module from the installed wheel and runs `stateset` from it. macOS is not tested in CI yet.

To change the version, change `version` in `pyproject.toml`, `__version__` in `src/stateset/__init__.py` and the version in the status line of `README.md` together, then run `uv lock`. `tests/test_version.py` fails when any of these differ, and CI fails when `uv.lock` is stale.

stateset was part of [uiprobe](https://github.com/NekoBend/uiprobe) before it had a repository of its own. The commits that came along name the pull requests of that repository as `NekoBend/uiprobe#N`, and speak of files that stayed there.

## The tests

The tests need no device and no adb. They use a fake adb server on a loopback port, and a guard makes any test that tries to reach another address or start another program fail. `tests/fake_device.py` is a fake Android device on that server. It lets a test start two kinds of program: a file in the test's own temporary folder with the single argument `start-server`, as a stand-in for adb, and, while the test holds the fixture `local_sh`, `/bin/sh -c SCRIPT` for exactly the script that it registered. `tests/test_vibrate.py` runs the vibrate script that way, on stand-ins for `getprop` and `cmd`. The tests that need a shell script are skipped on Windows.

The guard works inside each test only, not while the test files are loaded, and it is no sandbox: it catches mistakes, not code that wants to get around it.

For a stronger guarantee on Linux, run the tests inside a network namespace that has no route out. With `UIPROBE_TEST_REQUIRE_OFFLINE=1` the session refuses to start when the process still has one:

```sh
uv sync
UIPROBE_TEST_REQUIRE_OFFLINE=1 unshare -rn uv run --offline pytest
```

`tests/test_docs.py` checks the links and the examples of the documentation. It reads simple Markdown only and fails on anything else: links as `[text](target)`, code between single backticks that ends on its line, and blocks of code between fences at the start of a line, with `sh`, `console` or `python`. Outside of these blocks no text stands behind four spaces or a tab at the start of a line or of a quotation, and no backtick is escaped.

## The dependencies

`pyproject.toml` names one full commit each of [uiprobe](https://github.com/NekoBend/uiprobe) and [adbguest](https://github.com/NekoBend/adbguest), and the tag of one version of [adbwire](https://github.com/NekoBend/adbwire); `uv.lock` holds the commit of that tag. The tag must be the one that uiprobe names, or `uv lock` fails: one package cannot come from two places. Run `uv sync` after switching to a branch that uses other ones.

Some files under `tests/` are copies from uiprobe and adbwire: the guards, the fake adb server, the fake device and the scanners of the source. The first line of each names the file and the commit it comes from. Do not change a copy here: change the file where it comes from, then copy it.

To use a newer version or commit of a dependency:

1. Write its tag (adbwire), or its full commit id with the version in the comment (the others), in `dependencies` in `pyproject.toml`. With a newer uiprobe, take the tag of adbwire that it names.
2. Run `uv lock` and `uv sync`.
3. Copy each file of `COPIES` in `tests/test_own_dependencies.py` that comes from it anew, and put the line with the new commit above it.

`tests/test_own_dependencies.py` fails when `pyproject.toml`, `uv.lock`, the first lines of the copies and the installed packages do not go together. It cannot see whether the text of a copy is the one of that commit.

## Rules of the source

stateset imports only the standard library, adbwire, adbguest and a few modules of uiprobe: `uiprobe.device`, `uiprobe.device.readstate`, `uiprobe.device.screen` and `uiprobe.errors`, and for the command line also `uiprobe._clishared`, the parts that every program built on uiprobe shares. `tests/test_layers.py` lists them, and every module of stateset, so a new one has to be added there.

| Module | What it does |
| --- | --- |
| `stateset.device` | `stateset.Device`: `uiprobe.Device` plus the mixins for the animations, apps, the dark mode, the font size, rotation and vibration. |
| `stateset.change` | What the changes of a state share: the request, its reply and the `with` form. |
| `stateset.darkmode` | The dark mode: the words of each Android version, the read and the change. |
| `stateset.apps`, `stateset.launch` | Starting and stopping an app, and reading the reply of `am start`. |
| `stateset.animations` | The animations: the three settings that are read and written. |
| `stateset.fontsize` | The font size: the setting that is read and written, and the wait after a change. |
| `stateset.rotation` | The rotation of the screen: the settings that are read and written, and how the reply is read. |
| `stateset.errors` | `StateFailedError`. |
| `stateset.vibrate` | The vibration: the script that is sent, and how its reply is read. |
| `stateset.clipboard` | Text on the device clipboard, through the helper of adbguest. `uidrive` builds its paste route on this mixin; `stateset.Device` does not have it. |
| `stateset.state` | What the mixins declare for the type checker. |
| `stateset.cli` | The command line. |

uidrive and uicrawl use names of stateset that are not public. `tests/test_promised_names.py` lists the names that they use: look there before you change or remove one that nothing here uses.

A `Device` can be pinned (`pin=True`): it then remembers the identity of the device, and a request that changes the device goes out only while that device is proven: adb lists it, ready, under the same serial and the same transport number, and adbwire has seen nothing since the identity was last read, such as a failed request, that calls for a new read. That is not every replacement: a device that took over both the serial and the number between two requests goes unnoticed, and requests of one `Device` from several threads are not covered at all ([What the pin does not see](https://github.com/NekoBend/uiprobe/blob/main/docs/python.md#what-the-pin-does-not-see)). A `Device` is not pinned unless you ask for it, and the command line never pins: each request then goes to whatever device has the serial at that moment ([what that means for a launch](safety.md#what-is-sent)).

For the pin, a request sent through `_shell` or `_shell_text` counts as one that changes the device unless it is marked as a read. stateset marks four: the reads of the animations, the dark mode, the font size and the rotation. A command that starts with an entry of the floor counts even when marked: the fixed list of adbwire (`input `, `monkey ` and `am `) and what a mixin declares in `_CHANGING_PREFIXES`, here `am `, `monkey `, `settings put system `, `settings delete system `, `cmd uimode night `, `settings put system font_scale `, `settings delete system font_scale`, `settings put global ` and the start of the vibrate script. `tests/test_pin_floor.py` and `tests/test_read_only_requests.py` check this.

The source of stateset opens no file and no socket and starts no process itself; adbwire, through which it reaches the device, opens the connection to the adb server and can start that server (`adb start-server`). `tests/test_offline_guard.py` checks the source of stateset; it is a review aid, not a defense against deliberate evasion.
