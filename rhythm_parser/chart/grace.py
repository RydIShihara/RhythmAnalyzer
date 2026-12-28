from fractions import Fraction
from rhythm_parser.chart.rhythm import duration, note_markers, display_value, grace_groups


def grace_display(entries):
    owners = grace_groups(entries)
    totals = [duration(e['value']) for e in entries]
    for i, owner in enumerate(owners):
        if owner != i:
            # The interval preceding a pre-grace belongs to the preceding main.
            receiver = owner if note_markers(entries[i]['value'])[1] == 'after' or i == 0 else i-1
            while receiver > 0 and owners[receiver] != receiver:
                receiver -= 1
            if owners[receiver] != receiver:
                receiver = owner
            totals[receiver] += totals[i]
            totals[i] = Fraction(0)
    result = []
    for i, entry in enumerate(entries):
        base, kind, dashed = note_markers(entry['value'])
        if kind:
            interval = entries[i-1]['value'] if kind == 'after' else entry['value']
            value = display_value(Fraction(4) / duration(interval))
        else:
            value = display_value(Fraction(4) / totals[i]) if totals[i] else base
        result.append({'owner': owners[i], 'grace': kind, 'value': value + ('!' if dashed else '')})
    return result

def grace_positions(plan, positions):
    """Shared SVG and editor coordinates; source positions remain untouched."""
    result = []
    for i, item in enumerate(plan):
        owner = item['owner']
        x, y = positions[i], 12
        if item['grace']:
            # Preserve each onset's horizontal rhythm spacing. The reference
            # 48th grace is at 4 - .027 units; retain only that optical inset,
            # rather than applying its entire displacement to every duration.
            inset = min(.027, abs(x-positions[owner]))
            x += inset if item['grace'] == 'before' else -inset
            y = 9.76995
        result.append((x, y))
    return result
