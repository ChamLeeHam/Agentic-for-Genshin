"""Resolve bundled resources independently of the current working directory."""
from pathlib import Path
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[3]
if hasattr(sys, '_MEIPASS'):
    ASSETS = Path(sys._MEIPASS) / 'assets'
elif (PROJECT_ROOT / 'assets').is_dir():
    ASSETS = PROJECT_ROOT / 'assets'
else:
    ASSETS = Path(sys.prefix) / 'share' / 'genshin-assistant' / 'assets'
