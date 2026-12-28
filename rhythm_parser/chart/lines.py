import ast
import math
from fractions import Fraction


def parse_line_rules(line):
    """Return validated offsets, measured in quarter-note beats before speed."""
    body = line.strip().removeprefix('timing(').removesuffix(';').removesuffix(')')
    parts = body.split(',', 5)
    if len(parts) < 6:
        return {}
    try:
        rules = ast.literal_eval(parts[5].strip())
        if not isinstance(rules, dict) or rules.keys() - {'beats', 'accents'}:
            raise ValueError('第六个参数只能包含 beats 和 accents')
        length = Fraction(parts[2])
        result = {}
        for name, values in rules.items():
            if not isinstance(values, (list, tuple)):
                raise ValueError(f'{name} 必须是位置列表')
            offsets = sorted({Fraction(str(value)) for value in values})
            if any(value < 0 or value >= length for value in offsets):
                raise ValueError(f'{name} 的位置必须满足 0 <= 位置 < {length}')
            result[name] = offsets
        return result
    except (ValueError, TypeError, SyntaxError, ZeroDivisionError) as error:
        raise ValueError(f'无效的 timing 节拍线设置: {line.strip()}\n{error}') from error

def repeat_line_positions(offsets, anchor, length, speed, end, include_intro=False, left=0):
    """Repeat local offsets, clipping at the next timing or end of the chart."""
    period = length * speed
    if period <= 0:
        raise ValueError('自定义节拍线需要正的小节长度和倍率')
    first = float(anchor)
    period = float(period)
    if include_intro:
        first -= math.ceil((first-float(left)) / period) * period
    measure = first
    while measure < end - 1e-9:
        for offset in offsets:
            position = measure + float(offset * speed)
            if left - 1e-9 <= position < end - 1e-9:
                yield position
        measure += period
