"""Refuse writes under bot-pc. Lab-only helper — never opens a protected path."""

from __future__ import annotations

from pathlib import Path

BOT_PC_ROOT = Path(r"E:\artémis\bot-pc").resolve()
LAB_ROOT = Path(r"E:\artémis\artemis-v2-lab").resolve()


class LabWriteForbidden(Exception):
    """Raised before any open() toward BASELINE / bot-pc."""


def is_under(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root)
        return True
    except ValueError:
        return False


def assert_lab_write(path: Path | str) -> Path:
    target = Path(path)
    if is_under(target, BOT_PC_ROOT):
        raise LabWriteForbidden(str(target))
    return target


def guarded_write(path: Path | str, data: str, encoding: str = "utf-8") -> None:
    target = assert_lab_write(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(data, encoding=encoding)
