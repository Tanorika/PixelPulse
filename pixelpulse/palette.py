"""Shared heart-rate bands used by the desktop and Unity asset generator."""

import json
from pathlib import Path

BANDS = json.loads((Path(__file__).parent / "assets" / "heart_rate_colors.json").read_text(encoding="utf-8"))["bands"]


def band_for_bpm(bpm: int) -> dict:
    return next((band for band in BANDS if bpm < band["upperBpm"]), BANDS[-1])
