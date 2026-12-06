"""Writes only under the pilot output directory. No other roots named."""

from __future__ import annotations

from pathlib import Path


class OutputWriteForbidden(Exception):
    pass


def assert_output_write(path: Path | str, output_root: Path) -> Path:
    target = Path(path)
    root = output_root.resolve()
    try:
        target.resolve().relative_to(root)
    except ValueError as exc:
        raise OutputWriteForbidden(str(target)) from exc
    return target


def write_text(path: Path, data: str, output_root: Path) -> None:
    target = assert_output_write(path, output_root)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(data, encoding="utf-8")
