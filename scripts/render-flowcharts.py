"""Rasterize this repository's generated SVG subset with Pillow and CJK fonts.

No browser, SVG delegate, network access or font-cache writes are required.
Unsupported drawing elements fail explicitly instead of producing partial PNGs.
"""
import argparse
import math
import os
from pathlib import Path
import re
import xml.etree.ElementTree as ET

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]


def font_path(bold):
    supplied = os.environ.get('GENSHIN_DIAGRAM_FONT_BOLD' if bold else 'GENSHIN_DIAGRAM_FONT')
    candidates = [supplied] if supplied else []
    candidates += [
        '/System/Library/Fonts/STHeiti Medium.ttc' if bold else '/System/Library/Fonts/STHeiti Light.ttc',
        'D:/Windows/Fonts/msyhbd.ttc' if bold else 'D:/Windows/Fonts/msyh.ttc',
        'C:/Windows/Fonts/msyhbd.ttc' if bold else 'C:/Windows/Fonts/msyh.ttc',
        '/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc' if bold else '/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc',
    ]
    for path in candidates:
        if path and Path(path).is_file():
            return path
    raise SystemExit('Set GENSHIN_DIAGRAM_FONT and GENSHIN_DIAGRAM_FONT_BOLD to CJK font files.')


def render(source, scale=2):
    svg = ET.parse(source).getroot()
    width, height = int(svg.attrib['width']), int(svg.attrib['height'])
    canvas = Image.new('RGB', (width * scale, height * scale), 'white')
    draw = ImageDraw.Draw(canvas)
    fonts = {}

    def points(value):
        values = [float(n) * scale for n in re.findall(r'-?\d+(?:\.\d+)?', value)]
        return list(zip(values[::2], values[1::2]))

    for element in svg:
        tag = element.tag.rsplit('}', 1)[-1]
        a = element.attrib
        if tag in ('title', 'desc', 'defs'):
            continue
        fill = a.get('fill', 'black')
        fill = None if fill == 'none' else fill
        stroke = a.get('stroke')
        thickness = max(1, round(float(a.get('stroke-width', 1)) * scale))
        if tag == 'rect':
            x, y, w, h = (float(a.get(k, 0)) * scale for k in ('x', 'y', 'width', 'height'))
            draw.rounded_rectangle((x, y, x + w, y + h), radius=float(a.get('rx', 0)) * scale,
                                   fill=fill, outline=stroke, width=thickness)
        elif tag == 'polygon':
            vertices = points(a['points'])
            draw.polygon(vertices, fill=fill)
            if stroke:
                draw.line(vertices + vertices[:1], fill=stroke, width=thickness, joint='curve')
        elif tag == 'path':
            if re.search(r'[A-KN-Za-kn-z]', a['d']):
                raise ValueError('Only M/L paths are supported')
            vertices = points(a['d'])
            if 'stroke-dasharray' in a:
                for start, end in zip(vertices, vertices[1:]):
                    distance = math.dist(start, end)
                    for offset in range(0, math.ceil(distance), 12 * scale):
                        stop = min(distance, offset + 7 * scale)
                        segment = [tuple(start[i] + (end[i] - start[i]) * t / distance for i in (0, 1)) for t in (offset, stop)] if distance else []
                        if segment:
                            draw.line(segment, fill=stroke, width=thickness)
            else:
                draw.line(vertices, fill=stroke, width=thickness, joint='curve')
            if a.get('marker-end'):
                end = vertices[-1]
                previous = next(v for v in reversed(vertices[:-1]) if v != end)
                angle = math.atan2(end[1] - previous[1], end[0] - previous[0])
                length, half = 11 * scale, 5 * scale
                base = (end[0] - length * math.cos(angle), end[1] - length * math.sin(angle))
                draw.polygon([end, (base[0] - half * math.sin(angle), base[1] + half * math.cos(angle)),
                              (base[0] + half * math.sin(angle), base[1] - half * math.cos(angle))], fill=stroke)
        elif tag == 'text':
            size = round(float(a.get('font-size', 18)) * scale)
            bold = int(a.get('font-weight', 400)) >= 600
            key = (size, bold)
            if key not in fonts:
                fonts[key] = ImageFont.truetype(font_path(bold), size)
            x, y = float(a['x']) * scale, float(a['y']) * scale
            anchor = {'middle': 'ms', 'end': 'rs', 'start': 'ls'}[a.get('text-anchor', 'start')]
            target = canvas
            if 'transform' in a:
                match = re.fullmatch(r'rotate\((-?[\d.]+) ([\d.]+) ([\d.]+)\)', a['transform'])
                if not match:
                    raise ValueError('Unsupported text transform')
                target = Image.new('RGBA', canvas.size)
            ImageDraw.Draw(target).text((x, y), ''.join(element.itertext()), font=fonts[key], fill=fill, anchor=anchor)
            if target is not canvas:
                angle, cx, cy = map(float, match.groups())
                target = target.rotate(-angle, center=(cx * scale, cy * scale), resample=Image.Resampling.BICUBIC)
                canvas.paste(target, (0, 0), target)
        else:
            raise ValueError(f'Unsupported SVG element: {tag}')
    destination = source.with_suffix('.png')
    canvas.resize((width, height), Image.Resampling.LANCZOS).save(destination)
    print(destination.relative_to(ROOT))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('sources', nargs='*', type=Path)
    args = parser.parse_args()
    for source in args.sources or [ROOT / 'docs/images/project-flow.svg', ROOT / 'docs/images/rag-flow.svg']:
        render(source.resolve())
