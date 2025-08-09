#!/usr/bin/env python3

"""
Simple line selector picker.

Controls:
    ↑ / k     - move up
    ↓ / j     - move down
    Space     - toggle selection of the current line
    Enter     - accept (if any selected -> output all selected; else -> output current)
    Esc       - select all (outputs all lines)
"""

import os
import re
import select
import sys
import termios
import unicodedata
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import BinaryIO

ansi_escape = re.compile(r"(?:\x1B[@-Z\\-_]|\x1B\[[0-?]*[ -/]*[@-~])")


def strip_ansi(s: str) -> str:
    """Strips ANSI escape codes."""
    return ansi_escape.sub("", s)


def visible_width(s: str) -> int:
    """
    Approximate number of terminal character cells taken by string s, ignoring ANSI codes.
    """
    s2 = strip_ansi(s)
    w = 0
    for ch in s2:
        ea = unicodedata.east_asian_width(ch)
        if ea in {"F", "W"}:
            w += 2
        else:
            w += 1
    return w


@contextmanager
def open_tty() -> Iterator[BinaryIO]:
    """
    Return a binary file object for /dev/tty if available, else sys.stdin.buffer.
    """
    tty_path = Path("/dev/tty")
    if tty_path.exists():
        try:
            with tty_path.open("r+b", buffering=0) as f:
                yield f
                return
        except OSError:
            pass
    yield sys.stdin.buffer


@contextmanager
def raw_terminal_mode(fd: int) -> Iterator[None]:
    """
    Put terminal in no echo, non-canonical mode and restore on exit.
    """
    try:
        old_attrs = termios.tcgetattr(fd)
    except (termios.error, OSError):
        old_attrs = None

    if old_attrs is None:
        yield
        return

    new_attrs = termios.tcgetattr(fd)
    new_attrs[3] = new_attrs[3] & ~(termios.ECHO | termios.ICANON)
    new_attrs[6][termios.VMIN] = 1
    new_attrs[6][termios.VTIME] = 0
    termios.tcsetattr(fd, termios.TCSADRAIN, new_attrs)
    try:
        yield
    finally:
        with suppress(termios.error, OSError):
            termios.tcsetattr(fd, termios.TCSADRAIN, old_attrs)


def safe_write(fd: int, b: bytes) -> None:
    """
    Write bytes to fd but ignore EPIPE/OSError.
    """
    with suppress(OSError):
        os.write(fd, b)


def read_key(fd: int, timeout: float = 0.03) -> bytes:
    """
    Read a single key from fd. If an ESC is read, try to collect the rest of
    the sequence within a short timeout to capture arrow keys.
    """
    try:
        c = os.read(fd, 1)
    except OSError:
        return b""

    if not c:
        return b""

    if c == b"\x1b":
        rest = b""
        for _ in range(2):
            r, _, _ = select.select([fd], [], [], timeout)
            if not r:
                break
            try:
                rest += os.read(fd, 1)
            except OSError:
                break
        return c + rest
    return c


def draw_menu(fd: int, prompt: str, lines: list[str], current_idx: int, selected_set: set[int]) -> None:
    """
    Render the interactive menu. The selection checkbox ([x]/[ ]) is rendered
    at the right side of the terminal. Lines may contain ANSI sequences and are preserved.
    """
    try:
        cols = os.get_terminal_size(fd).columns
    except OSError:
        cols = 80

    safe_write(fd, b"\x1b[H\x1b[J")  # home + clear
    safe_write(fd, prompt.encode("utf-8"))
    for i, line in enumerate(lines):
        sel_mark = "[x]" if i in selected_set else "[ ]"
        prefix = "> " if i == current_idx else "  "

        prefix_w = visible_width(prefix)
        content_w = visible_width(line)
        sel_w = visible_width(sel_mark) + 1  # space gap
        pad = cols - (prefix_w + content_w + sel_w)
        pad = max(pad, 1)

        row = f"{prefix}{line}{' ' * pad}{sel_mark}\n"
        safe_write(fd, row.encode("utf-8", "ignore"))


def picker(lines: list[str]) -> list[str] | None:
    """
    Interactive picker main loop.
    Returns a list of selected plain (ANSI-stripped) lines, or None if canceled in an environment
    where interactive TTY operations are unavailable.
    """
    if not lines:
        return []

    prompt = "↑/↓ (j/k) to move, Space to toggle, Enter to accept, Esc to select all:\n\n"

    with open_tty() as tty:
        tty_fd = tty.fileno()
        with raw_terminal_mode(tty_fd):
            safe_write(tty_fd, b"\x1b[?25l")  # hide cursor
            try:
                current = 0
                selected: set[int] = set()

                while True:
                    draw_menu(tty_fd, prompt, lines, current, selected)
                    key = read_key(tty_fd)

                    if key in (b"\x1b[A", b"\x1bOA", b"k", b"K"):  # up
                        current = (current - 1) % len(lines)
                    elif key in (b"\x1b[B", b"\x1bOB", b"j", b"J"):  # down
                        current = (current + 1) % len(lines)
                    elif key == b" ":
                        if current in selected:
                            selected.remove(current)
                        else:
                            selected.add(current)
                    elif key in (b"\r", b"\n"):  # enter
                        break
                    elif key == b"\x1b":  # Esc pressed alone -> select all and exit
                        selected = set(range(len(lines)))
                        break
                    # ignore other keys

                safe_write(tty_fd, b"\x1b[H\x1b[J")  # clear before exiting
            finally:
                safe_write(tty_fd, b"\x1b[?25h")  # show cursor again

    # if selected contains items -> output them; otherwise output the currently highlighted line
    return [strip_ansi(lines[i]) for i in sorted(selected)] if selected else [strip_ansi(lines[current])]


def main() -> int:
    raw_input = sys.stdin.read()
    lines = raw_input.splitlines()
    if not lines:
        return 1

    try:
        result = picker(lines)
    except KeyboardInterrupt:
        print("Interrupted.", file=sys.stderr)
        return 130

    if result is None:
        # environment didn't support interactive TTY ops
        return 2

    sys.stdout.write("\n".join(result) + "\n")
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
