"""Fixed system font candidates for Chinese report images on each platform."""
import os
import sys
from pathlib import Path


def font_paths(style='normal'):
    if sys.platform == 'darwin':
        root = Path('/System/Library/Fonts')
        # Supplemental fonts ship with macOS; do not download fonts at runtime.
        names = ['Supplemental/Songti.ttc', 'Supplemental/Arial Unicode.ttf', 'PingFang.ttc']
        if style == 'code':
            names = ['Menlo.ttc', *names]
        return [root / name for name in names]
    root = Path(os.environ.get('WINDIR', r'C:\Windows')) / 'Fonts'
    names = ['consola.ttf', 'msyh.ttc'] if style == 'code' else (
        ['msyhbd.ttc', 'msyh.ttc'] if style == 'bold' else ['msyh.ttc', 'msyhl.ttc', 'simhei.ttf'])
    return [root / name for name in names]
