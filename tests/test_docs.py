"""The documentation: its examples import what exists, its links have a target.

Every ```python block of README.md and docs is parsed and each of its imports is
run; nothing else of an example runs, because the examples talk to a device. A
link inside the repository must lead to a file, and to a heading of it when it
names one. Links to other sites are not followed. The pages use one form of link,
``[text](target)``, and one form of code block, whose fences stand alone at the
start of a line, the first with its language. Any other form is reported, because
it would not be read here.
"""

from __future__ import annotations

import ast
import importlib
import re
from pathlib import Path

import pytest

ROOT = next(
    path
    for path in Path(__file__).resolve().parents
    if (path / "pyproject.toml").is_file()
)
FILES = [
    ROOT / "README.md",
    ROOT / "SECURITY.md",
    *sorted((ROOT / "docs").rglob("*.md")),
]
# A block of code: its language and its text.
BLOCK = re.compile(r"^```(\w+)\n(.*?)^```$", re.MULTILINE | re.DOTALL)
# What is left of a fence that is not of that form.
FENCE = re.compile(r"^.*(?:```|~~~).*$", re.MULTILINE)
LINK = re.compile(r"\]\(([^)]*)\)")
# ``[text][name]`` and ``[name]: target``.
REFERENCE = re.compile(r"\]\[|^\W*\[[^\]]+\]:", re.MULTILINE)
SPAN = re.compile(r"`[^`\n]+`")


def heading_ids(text: str) -> set[str]:
    """Return the names by which GitHub links to the headings of `text`."""
    text = BLOCK.sub("", text)
    found = set()
    for title in re.findall(r"^#+ (.+)$", text, flags=re.MULTILINE):
        kept = re.sub(r"[^\w\- ]", "", title.lower())
        found.add(kept.replace(" ", "-"))
    return found


def broken_links(path: Path) -> list[str]:
    """Return the links of the page at `path` into the repository with no target,
    and each link and fence of another form than the pages use."""
    text = BLOCK.sub("", path.read_text(encoding="utf-8"))
    broken = FENCE.findall(text)
    text = SPAN.sub("`code`", text)
    broken += [match.group() for match in REFERENCE.finditer(text)]
    for link in LINK.findall(text):
        if re.fullmatch(r"https://\S+", link):
            continue
        file, _, heading = link.partition("#")
        target = path.parent / file if file else path
        if not target.exists() or (
            heading and heading not in heading_ids(target.read_text(encoding="utf-8"))
        ):
            broken.append(link)
    return broken


def example_imports(text: str) -> list[tuple[str, str]]:
    """Return (module, name) of each import in the examples of `text`; the name of
    a module that is imported as a whole is empty."""
    found = []
    for language, body in BLOCK.findall(text):
        if language != "python":
            continue
        for node in ast.walk(ast.parse(body)):
            if isinstance(node, ast.Import):
                found += [(alias.name, "") for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                # The dots of a relative import stay: it cannot work in an example.
                module = "." * node.level + (node.module or "")
                found += [(module, alias.name) for alias in node.names]
    return found


@pytest.mark.parametrize("path", FILES, ids=lambda path: path.name)
def test_every_link_into_the_repository_has_a_target(path: Path) -> None:
    assert broken_links(path) == []


def test_a_broken_link_is_found(tmp_path: Path) -> None:
    page = tmp_path / "page.md"
    page.write_text(
        "# A `b` title\n[1](#a-b-title) [2](page.md#a-b-title) [3](#gone)"
        " [4](gone.md) [5](https://example.com/gone.md)\n",
        encoding="utf-8",
    )
    assert broken_links(page) == ["#gone", "gone.md"]


@pytest.mark.parametrize(
    "text",
    [
        '[1](page.md "Title")',
        "[1][page]",
        "[page]: page.md",
        "> [page]: page.md",
        "- [page]: page.md",
        "[1](<page.md>)",
    ],
)
def test_another_form_of_link_is_refused(tmp_path: Path, text: str) -> None:
    page = tmp_path / "page.md"
    page.write_text(f"{text}\n\n`[1][code]`\n", encoding="utf-8")
    assert len(broken_links(page)) == 1


def test_the_examples_import_what_exists() -> None:
    imports = [
        item for path in FILES for item in example_imports(path.read_text("utf-8"))
    ]
    assert ("stateset", "Device") in imports
    for module, name in imports:
        loaded = importlib.import_module(module)
        assert not name or hasattr(loaded, name), (module, name)


def test_code_is_not_read_as_links(tmp_path: Path) -> None:
    text = (
        "```sh\nstateset --help\n```\n\n[1](gone.md)\n\n"
        '```python\nfrom stateset import cli\n\na["b"]["c"]\n```\n'
    )
    page = tmp_path / "page.md"
    page.write_text(text, encoding="utf-8")
    assert broken_links(page) == ["gone.md"]
    assert example_imports(text) == [("stateset", "cli")]


@pytest.mark.parametrize(
    "first",
    ["``` sh", "```sh ", "```shell-session", "```", "  ```sh", "- ```sh", "> ```sh"],
)
def test_a_fence_of_another_form_is_refused(tmp_path: Path, first: str) -> None:
    page = tmp_path / "page.md"
    for block in (f"{first}\ncode\n```\n", f"{first.replace('`', '~')}\ncode\n~~~\n"):
        page.write_text(f"{block}\n[1](gone.md)\n", encoding="utf-8")
        assert first.replace("`", block.strip()[-1]) in broken_links(page)


def test_a_relative_import_is_told_from_an_absolute_one() -> None:
    text = "```python\nfrom .stateset import Device\nfrom stateset import cli\n```\n"
    assert example_imports(text) == [(".stateset", "Device"), ("stateset", "cli")]
    with pytest.raises(TypeError):
        importlib.import_module(".stateset")
