# /marketmirror/forecast_policy.py
"""Conservative publication limits; never a substitute for model qualification."""
import math
from datetime import date

HISTORY_RATIO = 12
FORECAST_RATIO = 15
MAX_FUTURE_MONTHS = 180
INITIAL_FUTURE_MONTHS = 24
MAX_QUALIFICATION_MONTHS = 60
REQUIRED_SERIES = ('home', 'home_lower', 'home_upper', 'rent', 'stock', 'cpi', 'rate15', 'rate30')


def month_index(month):
    if not isinstance(month, str) or len(month) != 7 or month[4] != '-':
        raise ValueError('Expected YYYY-MM month')
    parsed = date.fromisoformat(month + '-01')
    return parsed.year * 12 + parsed.month - 1


def month_label(index):
    year, month = divmod(index, 12)
    return f'{year:04d}-{month + 1:02d}'


def series_limit(observed, series=None):
    """Use the longest continuous verified run, not elapsed time or filled gaps."""
    indices = []
    for month, value in observed.items():
        if not isinstance(value, (float, int)) or isinstance(value, bool) or not math.isfinite(value):
            continue
        if (series == 'stock' and value <= -1) or (series != 'stock' and value <= 0):
            continue
        try:
            indices.append(month_index(month))
        except ValueError:
            continue
    indices = sorted(set(indices))
    longest = run = 0
    previous = None
    for index in indices:
        run = run + 1 if previous is not None and index == previous + 1 else 1
        longest = max(longest, run)
        previous = index
    months = min(MAX_FUTURE_MONTHS, longest * FORECAST_RATIO // HISTORY_RATIO)
    return {'verified_months': len(indices), 'continuous_months': longest,
            'limit_months': months, 'last_verified': month_label(indices[-1]) if indices else None,
            'through': month_label(indices[-1] + months) if indices else None}


def publication_policy(data):
    limits = {key: series_limit(data.get(key, {}), key) for key in REQUIRED_SERIES}
    complete = all(item['through'] is not None for item in limits.values())
    through = min(item['through'] for item in limits.values()) if complete else None
    return {'history_ratio': HISTORY_RATIO, 'forecast_ratio': FORECAST_RATIO,
            'cap_months': MAX_FUTURE_MONTHS, 'series': limits,
            'shared_through': through,
            'limiting_series': [key for key, item in limits.items() if item['through'] == through],
            'potential_only': True}


def operational_endpoint(policy, qualified_months=INITIAL_FUTURE_MONTHS):
    if not policy['shared_through']:return None
    anchor=min(item['last_verified'] for item in policy['series'].values())
    return min(policy['shared_through'],month_label(month_index(anchor)+min(MAX_QUALIFICATION_MONTHS,qualified_months)))

def allowed_projection(policy, series, month):
    item = policy['series'].get(series)
    end = operational_endpoint(policy, policy.get('qualified_months',INITIAL_FUTURE_MONTHS))
    return bool(item and end and item['last_verified'] < month <= end)
