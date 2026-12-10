# /marketmirror/display_dates.py
"""Readable dates for HTML presentation; stored dates and API fields remain ISO."""
import re
from calendar import month_name

_PATTERN = re.compile(r'(?<![\w-])(\d{4})-(0[1-9]|1[0-2])(?:-(0[1-9]|[12]\d|3[01])(?:[T ]([01]\d|2[0-3]):([0-5]\d)(?::([0-5]\d)(?:\.\d+)?)?(Z|[+-]\d{2}:\d{2})?)?)?(?![\w-])')


def display_dates(value):
    def format_match(match):
        year, month, day, hour, minute, second, zone = match.groups()
        date = month_name[int(month)] + (f' {int(day)},' if day else '') + f' {year}'
        if hour is None:
            return date
        h = int(hour)
        return date + f' at {h % 12 or 12}:{minute}' + (f':{second}' if second else '') + (' AM' if h < 12 else ' PM') + (' ' + ('UTC' if zone == 'Z' else zone) if zone else '')
    return _PATTERN.sub(format_match, str(value) if value is not None else 'Not recorded')
