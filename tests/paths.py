"""Shared test paths: production resources stay in assets, scratch data in tmp."""
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
(REPO_ROOT / 'tmp').mkdir(exist_ok=True)
