# /marketmirror/gap_policy.py
"""Adjustable limits on temporary historical gap estimates, never on raw records."""
from dataclasses import dataclass, asdict
from collections import Counter
import pandas as pd
from . import automation

KEY = 'historical_gap_limits'

@dataclass(frozen=True)
class GapPolicy:
    consecutive: int = 2
    rolling: int = 3
    calendar: int = 3
    full_years: int = 0
    backfill_years: int = 5

    def __post_init__(self):
        for name, maximum in [('consecutive', 120), ('rolling', 12), ('calendar', 12), ('full_years', 10), ('backfill_years', 5)]:
            value = getattr(self, name)
            if type(value) is not int or not 0 <= value <= maximum:
                raise ValueError(f'{name}: choose a whole number from 0 to {maximum}.')

    def text(self):
        return (f'{self.consecutive} consecutive missing months; {self.rolling} in any rolling 12 months; '
                f'{self.calendar} in one calendar year; {self.full_years} completely missing calendar years per series; '
                f'{self.backfill_years} years of supported earlier home/rent estimates.')


def load(repo):
    # Lightweight read-only fixture repositories have no settings store.
    if not hasattr(repo, 'engine'):
        return GapPolicy()
    saved = automation.load(repo, KEY)
    values={k: v for k, v in saved.items() if k in asdict(GapPolicy())}
    if 'backfill_years' in values:values['backfill_years']=min(5,values['backfill_years'])
    return GapPolicy(**values)


def save(repo, data):
    try:
        policy = GapPolicy(**{k: int(data[k]) for k in asdict(GapPolicy())})
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError('Enter valid whole-number limits in all five fields.') from exc
    automation.save(repo, KEY, asdict(policy))
    return policy


def audit(observed, policy=None):
    """Missing *internal* months, with reasons an estimate is disallowed.

    A policy violation blocks the affected missing months, not unrelated periods.
    Complete missing years are counted across a source's observed span. Partial
    first/last years are not counted as gaps outside the publication range.
    """
    policy = policy or GapPolicy()
    if not observed:
        return {}
    first, last = min(observed), max(observed)
    missing = [str(m) for m in pd.period_range(first, last, freq='M') if str(m) not in observed]
    ordinals = {m: pd.Period(m, 'M').ordinal for m in missing}
    counts = Counter(m[:4] for m in missing)
    complete = {y for y, count in counts.items() if count == 12}
    reasons = {m: [] for m in missing}
    blocks = []
    for m in missing:
        if not blocks or ordinals[m] != ordinals[blocks[-1][-1]] + 1:
            blocks.append([])
        blocks[-1].append(m)
    for block in blocks:
        if len(block) > policy.consecutive:
            for m in block:
                reasons[m].append(f'{len(block)} consecutive missing months exceeds {policy.consecutive}')
        if len(complete) > policy.full_years and any(m[:4] in complete for m in block):
            for m in block:
                reasons[m].append(f'{len(complete)} completely missing years exceeds {policy.full_years}')
    # Any 12-month window that contains too many missing values is disallowed.
    for i, start in enumerate(missing):
        affected = [m for m in missing[i:] if ordinals[m] - ordinals[start] < 12]
        if len(affected) > policy.rolling:
            for m in affected:
                message = f'Rolling 12-month missing limit ({policy.rolling}) exceeded'
                if message not in reasons[m]: reasons[m].append(message)
    for m in missing:
        if counts[m[:4]] > policy.calendar:
            reasons[m].append(f'{counts[m[:4]]} missing months in {m[:4]} exceeds {policy.calendar}')
    return reasons
