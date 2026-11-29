"""
Remembered Grand Master
=======================

The one busking control that survives a restart. A box that reboots mid-show
should come back at the level the operator had the room at, not at full.
Every other override (blackout, freeze, colour, flash, strobe) comes back off.

Kept in a small JSON file next to the database, written atomically. A missing
or unreadable file means full, never an error. The fader posts every 40 ms
while dragged, so an unchanged level is not written again.
"""

import json
import logging
import math
import os
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

FILENAME = "busking.json"


def settings_path(data_dir: Optional[Path] = None) -> Path:
    if data_dir is None:
        from app.core.config import settings

        data_dir = settings.data_dir
    return Path(data_dir) / FILENAME


def _raw(data_dir: Optional[Path] = None) -> dict:
    try:
        raw = json.loads(settings_path(data_dir).read_text())
    except FileNotFoundError:
        return {}
    except Exception as e:
        logger.warning("Ignoring unreadable busking settings: %s", e)
        return {}
    return raw if isinstance(raw, dict) else {}


def load_grand_master(data_dir: Optional[Path] = None) -> float:
    """The saved grand master, 0-1. Full when nothing was saved."""
    value = _raw(data_dir).get("grand_master")
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return 1.0
    return max(0.0, min(1.0, float(value)))


def save_grand_master(level: float, data_dir: Optional[Path] = None) -> None:
    """Remember the grand master. Best effort: a read-only disk must not stop the show."""
    record = _raw(data_dir)
    rounded = round(max(0.0, min(1.0, float(level))), 4)
    if record.get("grand_master") == rounded:
        return
    record["grand_master"] = rounded
    path = settings_path(data_dir)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(record))
        os.replace(tmp, path)
    except Exception as e:
        logger.warning("Could not save busking settings to %s: %s", path, e)
