# Installation

stateset is not on PyPI. Both ways below install it from GitHub, so `git` is needed. Remove an [older uiprobe](#an-older-uiprobe-in-the-same-environment) from the environment first.

| You want | Run |
| --- | --- |
| the commands `stateset` and `uiprobe` and the Python packages, in a virtual environment | `pip install git+https://github.com/NekoBend/stateset.git` |
| only the command `stateset`, in an environment of its own | `uv tool install git+https://github.com/NekoBend/stateset.git` |

`uv tool install` does not offer the command `uiprobe`. [Install uiprobe](https://github.com/NekoBend/uiprobe#installation) in the same way when you want it too.

## An older uiprobe in the same environment

Older versions of uiprobe contained stateset. Two copies of one package in one environment write over each other's files, so remove such a uiprobe before you install stateset there:

| It was installed with | Remove it with |
| --- | --- |
| `pip install`, in a virtual environment | `pip uninstall uiprobe` |
| `uv pip install`, in a virtual environment | `uv pip uninstall uiprobe` |

A uiprobe that was installed with `uv tool install` is in an environment of its own, so its files are safe. An older one also offers a command `stateset`, its own older copy: remove it first (`uv tool uninstall uiprobe`), then install stateset. When you install uiprobe again, take a version that does not offer the command `stateset` any more. A uiprobe tool without that command can stay.

If both are in one environment already, [When packages were mixed](https://github.com/NekoBend/uiprobe/blob/main/docs/upgrading.md#when-packages-were-mixed) says how to repair it.

## Dependencies

Each is fetched from GitHub: adbwire at the tag of one version, the others at one commit. Beside them, stateset uses only the Python standard library.

| Package | What it does here |
| --- | --- |
| [uiprobe](https://github.com/NekoBend/uiprobe) | reads the device |
| [adbwire](https://github.com/NekoBend/adbwire) | talks to the adb server |
| [adbguest](https://github.com/NekoBend/adbguest) | builds the clipboard helper |

The clipboard helper puts text on the device clipboard and clears it. No command of stateset uses it; `uidrive type --via clipboard`, in the distribution [uidrive](https://github.com/NekoBend/uidrive), does.
