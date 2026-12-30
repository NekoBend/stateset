"""The documentation: its examples import what exists, its links have a target.

Every ```python block of README.md and docs is parsed and each of its imports is
run; nothing else of an example runs, because the examples talk to a device. A
link inside the repository must lead to a file, and to a heading of it when it
names one. Links to other sites are not followed. The pages use one form of link,
``[text](target)``, one form of code block, whose fences stand alone at the start
of a line, the first with a language of `LANGUAGES`, and single backticks. Any
other form is reported, because it would not be read here.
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
LANGUAGES = ("console", "python", "sh")
LINK = re.compile(r"\]\(([^)]*)\)")
# ``[text][name]`` and ``[name]: target``, wherever it stands in a line.
REFERENCE = re.compile(r"\]\[|\[[^\]]+\]:")
SPAN = re.compile(r"`[^`\n]+`")


def _escaped(line: str, place: int) -> bool:
    """Whether the backtick at `place` is escaped, so that it opens no span: an odd
    number of backslashes stands before it. (In a span a backslash is plain text.)"""
    before = line[:place]
    return (len(before) - len(before.rstrip("\\"))) % 2 == 1


def _odd_code(line: str) -> bool:
    """Whether a line of prose holds code that would not be told from its text."""
    text = line.lstrip("> \t")
    lead = line[: len(line) - len(text)]
    return (
        "``" in line
        or line.count("`") % 2 == 1
        or any(_escaped(line, span.start()) for span in SPAN.finditer(line))
        or (text != "" and ("    " in lead or "\t" in lead))
    )


def split_page(text: str) -> tuple[str, list[tuple[str, str]], list[str]]:
    """Return the prose of `text`, its blocks of code as (language, text), and
    each line with code of another form: another fence, two backticks in a row, a
    span that goes on in the next line, or a line that its indentation makes code.

    A fence of another form neither opens nor closes a block here.
    """
    prose: list[str] = []
    blocks: list[tuple[str, str]] = []
    other: list[str] = []
    language, body = "", []
    for line in text.splitlines():
        if language and line == "```":
            blocks.append((language, "\n".join(body)))
            language = ""
        elif not language and line in {f"```{name}" for name in LANGUAGES}:
            language, body = line.removeprefix("```"), []
        else:
            if "```" in line or "~~~" in line or (not language and _odd_code(line)):
                other.append(line)
            (body if language else prose).append(line)
    if language:
        other.append(f"```{language}")
    return "\n".join(prose), blocks, other


def heading_ids(text: str) -> set[str]:
    """Return the names by which GitHub links to the headings of `text`."""
    found = set()
    for title in re.findall(r"^#+ (.+)$", split_page(text)[0], re.MULTILINE):
        kept = re.sub(r"[^\w\- ]", "", title.lower())
        found.add(kept.replace(" ", "-"))
    return found


def broken_links(path: Path) -> list[str]:
    """Return the links of the page at `path` into the repository with no target,
    and each link and fence of another form than the pages use."""
    text, _, broken = split_page(path.read_text(encoding="utf-8"))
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
    for language, body in split_page(text)[1]:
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
        "1. [page]: page.md",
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
    "fence",
    ["``` sh", "```sh ", "```py", "```Python", "```", "  ```sh", "- ```sh", "~~~sh"],
)
def test_a_first_fence_of_another_form_is_refused(tmp_path: Path, fence: str) -> None:
    page = tmp_path / "page.md"
    page.write_text(f"{fence}\ncode\n```\n\n[1](gone.md)\n", encoding="utf-8")
    assert {fence, "gone.md"} <= set(broken_links(page))


@pytest.mark.parametrize("fence", ["``` ", " ```", "````", "~~~", None])
def test_a_last_fence_of_another_form_is_refused(
    tmp_path: Path, fence: str | None
) -> None:
    # What follows is taken for code, so the fence itself has to be reported.
    page = tmp_path / "page.md"
    end = "" if fence is None else f"{fence}\n"
    page.write_text(f"```sh\ncode\n{end}\n[1](gone.md)\n", encoding="utf-8")
    assert (fence or "```sh") in broken_links(page)


def test_code_between_double_backticks_is_refused(tmp_path: Path) -> None:
    page = tmp_path / "page.md"
    line = "Use ``a`` in [1](page.md) with ``b``."
    page.write_text(f"{line}\n", encoding="utf-8")
    assert line in broken_links(page)


def test_a_span_over_two_lines_is_refused(tmp_path: Path) -> None:
    # Its last backtick would pair with the first of the next span.
    page = tmp_path / "page.md"
    page.write_text("Run `uiprobe\ndevices` ([1](#gone)) or `adb`.\n", encoding="utf-8")
    assert broken_links(page)[:2] == ["Run `uiprobe", "devices` ([1](#gone)) or `adb`."]


def test_an_escaped_backtick_is_refused(tmp_path: Path) -> None:
    page = tmp_path / "page.md"
    for text in (
        "Type \\`, run `echo` ([1](page.md)), then type \\`.",
        "Type \\`, run `echo\nhello` ([1](#gone)), then type \\`.",
    ):
        page.write_text(f"{text}\n", encoding="utf-8")
        assert text.split("\n")[0] in broken_links(page), text


def test_a_backslash_in_a_span_is_text(tmp_path: Path) -> None:
    page = tmp_path / "page.md"
    for text in ("The folder `C:\\` and `a\\b`", "The file C:\\\\`NAME`\\\\x"):
        page.write_text(f"{text} ([1](#gone)).\n", encoding="utf-8")
        assert broken_links(page) == ["#gone"], text


@pytest.mark.parametrize("indent", ["    ", "\t", "      ", "  \t", ">     ", "> \t"])
def test_code_by_indentation_is_refused(tmp_path: Path, indent: str) -> None:
    page = tmp_path / "page.md"
    line = f"{indent}from stateset import Missing"
    page.write_text(f"Example:\n\n{line}\n", encoding="utf-8")
    assert broken_links(page) == [line]


def test_an_example_may_be_indented_inside_its_fences(tmp_path: Path) -> None:
    text = "```python\ndef f():\n    import stateset\n```\n   \n"
    page = tmp_path / "page.md"
    page.write_text(text, encoding="utf-8")
    assert broken_links(page) == []
    assert example_imports(text) == [("stateset", "")]


def test_a_relative_import_is_told_from_an_absolute_one() -> None:
    text = "```python\nfrom .stateset import Device\nfrom stateset import cli\n```\n"
    assert example_imports(text) == [(".stateset", "Device"), ("stateset", "cli")]
    with pytest.raises(TypeError):
        importlib.import_module(".stateset")
