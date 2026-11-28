"""The API/worker image must contain every top-level Python package the code imports.

A package missing from the image only shows up when the container starts
(ModuleNotFoundError), which offline tests otherwise never see.
"""

from __future__ import annotations

import re
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2]
NOT_IN_IMAGE = {"tests"}


def test_image_copies_every_top_level_package() -> None:
    packages = {
        p.name
        for p in BACKEND.iterdir()
        if p.is_dir() and (p / "__init__.py").exists() and p.name not in NOT_IN_IMAGE
    }
    assert packages >= {"app", "workers"}, "package discovery found too little"

    dockerfile = (BACKEND / "Dockerfile").read_text(encoding="utf-8")
    copied = set(re.findall(r"^COPY\s+(\S+)\s+\./\S+\s*$", dockerfile, flags=re.MULTILINE))
    missing = sorted(packages - copied)
    assert not missing, f"Dockerfile doesn't COPY these packages: {missing}"
