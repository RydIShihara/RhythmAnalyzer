"""Stable appearance keys for the offline note asset generator."""
SCALE = 6  # 输出像素 / 逻辑单位


def _token(value):
    if value is None:
        return ''
    if value is True:
        return '1'
    if value is False:
        return '0'
    if isinstance(value, float):
        return format(value, '.8g')
    return str(value)


def glyph_key(style):
    """Serialise a fixed-order appearance tuple into the stable appearance key."""
    if isinstance(style, str):
        return style
    return '|'.join(_token(value) for value in style)
