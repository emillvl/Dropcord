import io
import re
import sys
from importlib import import_module
from pathlib import Path

import pytest

from dropcord.cli import Mode, main, parse
from dropcord.errors import DropError

REEL = (
    "https://www.instagram.com/reel/Dg5d-BBIU0x/?utm_source=ig_web_copy_link&gwpx=NTc4MTIwNjQ2YQ=="
)
SIGNED = "https://example.org/Çiçek%20x%2F?part=a%2Bb&part=a==&bang=!xyz!#preserve"


@pytest.mark.parametrize("text", [REEL, f"[Link]({REEL})", f"[Link]({REEL.replace('&', r'\&')})"])
def test_reel_whole_argument(text):
    command = parse([text])
    assert command.raw_url == text
    assert command.url == REEL


@pytest.mark.parametrize(
    ("args", "mode", "target"),
    [
        ([SIGNED], Mode.SAVE, None),
        ([SIGNED, "--copy"], Mode.COPY, None),
        ([SIGNED, "--out", "Çiçek path"], Mode.SAVE, Path("Çiçek path")),
        ([SIGNED, "--info"], Mode.INFO, None),
        (["--clean"], Mode.CLEAN, None),
        (["--help"], Mode.HELP, None),
    ],
)
def test_exact_commands(args, mode, target):
    result = parse(args)
    assert result.mode == mode
    assert result.directory == target
    if args[0] == SIGNED:
        assert result.url == SIGNED


@pytest.mark.parametrize(
    "args",
    [
        [],
        ["--copy"],
        ["-"],
        ["--version"],
        ["-h"],
        [SIGNED, "--cop"],
        [SIGNED, "--all"],
        [SIGNED, "--out"],
        [SIGNED, "--out", ""],
        [SIGNED, "--out", "--info"],
        [SIGNED, "--copy", "--info"],
        [SIGNED, "--copy", "--copy"],
        ["--copy", SIGNED],
        [SIGNED, REEL],
        [SIGNED, "--help"],
        ["file:///C:/test.png"],
        ["https://user@site.test/x"],
        ["[https://example.org/photo](bad"],
        ["[a](https://example.org/photo) trailing"],
        ["https://example.org\\@evil.test/"],
        ["https://example.org/white space"],
        ["[x](https://example.org/a b)"],
        ["https://example.org:99999/a"],
    ],
)
def test_invalid_commands_stop_before_runtime(args, monkeypatch, capsys):
    monkeypatch.setattr(sys, "stdin", io.StringIO(SIGNED))
    monkeypatch.setitem(sys.modules, "dropcord.app", None)
    monkeypatch.setitem(sys.modules, "dropcord.clipboard", None)
    assert main(args) == 2
    assert "Usage" in capsys.readouterr().err
    with pytest.raises(DropError):
        parse(args)


@pytest.mark.parametrize("color", [False, True])
def test_help_does_not_start_runtime(monkeypatch, capsys, color):
    monkeypatch.setitem(sys.modules, "dropcord.app", None)
    if color:
        monkeypatch.setattr("dropcord.cli.supports_color", lambda stream: True)
    assert main(["--help"]) == 0
    output = capsys.readouterr()
    assert not output.err
    assert ("\x1b[1;97mDropcord\x1b[0m" in output.out) is color
    assert ("\x1b[94m--copy\x1b[0m" in output.out) is color
    plain = re.sub(r"\x1b\[[0-9;]+m", "", output.out)
    commands = plain.split("\nCommands\n", 1)[1].split("\nExamples\n", 1)[0]
    assert sum(form.startswith("  drop ") for form in commands.splitlines()) == 6
    if not color:
        assert "\x1b" not in output.out


def test_markdown_label_is_not_a_source():
    assert parse([f"[https://elsewhere.test]({SIGNED})"]).url == SIGNED
    cli = import_module("dropcord.cli")
    assert not hasattr(cli, "clipboard")
