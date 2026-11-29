"""Feeding the Trap Pack to the agent. This module never opens the pack's answer files.

Only files under `traps/pack/traps/` are ever copied anywhere. A `.csv` goes to the landing folder (a data file for the
pipeline); everything else goes to the notices folder. The bytes are copied as they are, so a Windows line-ending
conversion cannot change them (`.gitattributes` keeps the pack's bytes too).
"""

from __future__ import annotations

import shutil
from dataclasses import dataclass
from pathlib import Path

PACK_DIR = Path(__file__).resolve().parents[3] / "traps" / "pack"
INPUTS_DIR = PACK_DIR / "traps"


@dataclass(frozen=True)
class PackFile:
    path: Path

    @property
    def name(self) -> str:
        return self.path.name

    @property
    def number(self) -> str:
        return self.path.name.split("-", 1)[0]

    @property
    def relative(self) -> str:
        return self.path.relative_to(PACK_DIR).as_posix()

    @property
    def goes_to(self) -> str:
        """`landing` for a CSV (pipeline data), `notices` for everything else."""
        return "landing" if self.path.suffix.lower() == ".csv" else "notices"


def pack_files(inputs: Path = INPUTS_DIR) -> list[PackFile]:
    """The trap inputs in pack order (by file number). Nothing outside `inputs` is listed."""
    files = [PackFile(p) for p in inputs.rglob("*") if p.is_file()]
    return sorted(files, key=lambda f: (f.number, f.name))


def stage(file: PackFile, landing_dir: Path, notices_dir: Path) -> Path:
    """Copy one input, byte for byte, into the folder the agent watches for that kind of input."""
    target_dir = landing_dir if file.goes_to == "landing" else notices_dir
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / file.name
    shutil.copyfile(file.path, target)
    return target
