import os
import sys

_COLOR = os.getenv("NO_COLOR") is None and (
    os.getenv("FORCE_COLOR") is not None or sys.stdout.isatty()
)


def _c(code: str, text: str) -> str:
    return f"\033[{code}m{text}\033[0m" if _COLOR else text


DIM = lambda s: _c("2", s)
BOLD = lambda s: _c("1", s)
CYAN = lambda s: _c("36", s)
GREEN = lambda s: _c("32", s)
YELLOW = lambda s: _c("33", s)
RED = lambda s: _c("31", s)
MAGENTA = lambda s: _c("35", s)


def header() -> None:
    print(f"\n{MAGENTA('✦')} {BOLD('Aiko')}")


def ok(text: str) -> None:
    print(f"{GREEN('✓')} {text}")


def skip(text: str) -> None:
    print(f"{YELLOW('○')} {DIM(text)}")


def fail(text: str, err: object = None) -> None:
    detail = f" {DIM('—')} {RED(str(err))}" if err else ""
    print(f"{RED('✗')} {text}{detail}")


def info(text: str) -> None:
    print(f"{CYAN('●')} {text}")
