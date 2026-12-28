from fractions import Fraction


def processed_fraction(decimal_number):
    if decimal_number <= 0:
        raise ValueError('音符间隔必须大于 0')
    best_note_value = None
    best_error = float('inf')
    for denominator in (56, 64, 72, 80, 96):
        numerator = max(1, round(decimal_number * denominator))
        candidate = Fraction(numerator, denominator)
        difference = abs(decimal_number - float(candidate))
        if difference < best_error:
            best_error = difference
            best_note_value = candidate
    return 1 / best_note_value
