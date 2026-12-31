"""Rebuild the static browser and video symbols: python -m tools.build_note_glyphs."""
import base64
import json
from math import sqrt
from pathlib import Path
from xml.etree.ElementTree import Element, SubElement, tostring

from cairosvg import svg2png
from fontTools.pens.boundsPen import BoundsPen
from fontTools.svgLib.path import parse_path

from rhythm_parser.chart.rhythm import convert_dotted
from rhythm_parser.render.glyphs import SCALE, glyph_key
from rhythm_parser.render.strip import GRACE_VALUE_GLYPHS, NOTE_COLORS

ASSETS = Path(__file__).resolve().parents[1] / 'assets'
# The x origins are layout guides in the source artwork, not ink centres.
ORIGINS = {0: 923.962, 1: 923.962, 2: 927.935, 3: 927.935,
           4: 927.935, 5: 927.935, 6: 923.962, 7: 927.912, 14: 1348.08, 29: 9429.805}


def references():
    paths = json.loads((ASSETS / 'grace-reference.json').read_text(encoding='utf-8'))
    anchors, boxes = {}, {}
    for i, x in ORIGINS.items():
        pen = BoundsPen(None)
        parse_path(paths[str(i)]['d'], pen)
        left, top, right, bottom = pen.bounds
        y = (top + bottom) / 2
        anchors[i] = (x, y)
        boxes[i] = (left - x, top - y, right - x, bottom - y)
    return paths, anchors, boxes


def render(style, paths, anchors, boxes):
    kind, value, *flags = style
    svg = Element('svg', xmlns='http://www.w3.org/2000/svg')
    if kind == 'diamond' or (kind == 'circle' and flags[1] == 'plain'):
        diamond, dashed = kind == 'diamond', flags[0]
        scale = .75 if diamond and flags[1:] == ['grace'] else 1
        radius = 4.6 * sqrt(2) * scale if diamond else 5.75
        left = top = -radius
        right = bottom = radius
        for size, fill, stroke in [(radius, 'white' if diamond and not dashed else 'black', 'white'),
                                   (4.1 * sqrt(2) * scale if diamond else 5, value, 'black')]:
            attrs = {'fill': fill, 'stroke': stroke, 'stroke-width': str(.5 * scale)}
            if dashed and stroke == 'white':
                attrs['stroke-dasharray'] = f'{scale} {scale}' if diamond else '1.004 1.003'
            if diamond:
                SubElement(svg, 'polygon', attrs, points=f'0,{-size} {size},0 0,{size} {-size},0')
            else:
                SubElement(svg, 'circle', attrs, r=str(size))
    else:
        ref = kind == 'ref'
        index = value if ref else (2 if kind == 'grace' else 0)
        mirror = ref and flags[-1]
        left, top, right, bottom = boxes[index]
        if mirror:
            left, right = -right, -left
        for i in ([index] if ref else [index, index + 1]):
            x, y = anchors[i]
            attrs = {'fill': 'none', **paths[str(i)]}
            if i != index:
                attrs['fill'] = value
            elif not ref and flags[0]:
                attrs['stroke-dasharray'] = '1 1'
            transform = f'scale({-1 if mirror else 1} 1) translate({-x} {-y})'
            SubElement(svg, 'path', attrs, transform=transform)

    pad = 0.6 + float(svg[0].get('stroke-width', 0)) / 2
    left, top = min(left, 0) - pad, min(top, 0) - pad
    width, height = max(right, 0) + pad - left, max(bottom, 0) + pad - top
    w, h = round(width * SCALE), round(height * SCALE)
    ax, ay = round(-left * w / width, 2), round(-top * h / height, 2)
    svg.set('width', str(w))
    svg.set('height', str(h))
    svg.set('viewBox', f'{-ax / SCALE} {-ay / SCALE} {w / SCALE} {h / SCALE}')
    png = base64.b64encode(svg2png(bytestring=tostring(svg))).decode('ascii')
    return {'png': 'data:image/png;base64,' + png, 'ax': ax, 'ay': ay, 'w': w, 'h': h}


def palette_keys():
    diamonds = {color for value, color in NOTE_COLORS.items()
                if value.isdigit() and convert_dotted(value + '.').endswith('.')}
    diamonds.update(('gray', '#393939'))
    for color in sorted(set(NOTE_COLORS.values()) | {'gray'}):
        for dashed in (False, True):
            yield ('circle', color, dashed, 'plain')
            yield ('circle', color, dashed, 'grace')
            yield ('grace', color, dashed)
            yield ('diamond', color, dashed, 'grace')
            if color in diamonds:
                yield ('diamond', color, dashed)
    for index in sorted({4, 5, 6, *(glyph[0] for glyph in GRACE_VALUE_GLYPHS.values())}):
        yield ('ref', index, None, False, False)
    yield ('ref', 5, None, False, True)


if __name__ == '__main__':
    paths, anchors, boxes = references()
    palette = {glyph_key(s): render(s, paths, anchors, boxes) for s in palette_keys()}
    for name, data in [('note-glyphs', palette), ('note-anchors', anchors)]:
        (ASSETS / f'{name}.json').write_text(json.dumps(data, separators=(',', ':')), encoding='utf-8')
    print(f'{len(palette)} glyphs')
