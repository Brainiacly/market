# /marketmirror/gaps.py
"""Historical CPI estimates: bounded, labeled, never written to raw observations."""
import pandas as pd
from .gap_policy import GapPolicy, audit


def bounded_linear(observed, source, max_gap=1, policy=None):
    estimates = {}
    limits = audit(observed, policy) if policy is not None else None
    months = sorted(observed)
    for left, right in zip(months, months[1:]):
        a, b = pd.Period(left, 'M'), pd.Period(right, 'M')
        gap = b.ordinal - a.ordinal - 1
        if 0 < gap <= max_gap:
            for i in range(1, gap + 1):
                month = str(a+i)
                if limits is not None and limits.get(month): continue
                estimates[month] = dict(value=observed[left]+(observed[right]-observed[left])*i/(gap+1), source=source, method='Linear interpolation between published '+source+' observations', left=left, right=right)
    return estimates


def cpi_estimates(observed,max_gap=2,policy=None):
    return bounded_linear(observed,'cpi',policy.consecutive if policy else max_gap,policy)

def inflation_basis(observed):
    """Newest complete ten-year same-month interval from published CPI only.

    Search back up to eleven months if an annual anchor is missing, rather
    than fabricating that anchor or abandoning otherwise available history.
    Return the actual dates so comparison reports can disclose the basis.
    """
    if not observed:return None
    latest=pd.Period(max(observed),'M')
    for offset in range(12):
        end=latest-offset
        anchors=[str(end-12*i) for i in range(11)]
        if all(m in observed and observed[m]>0 for m in anchors):
            rate=sum(observed[a]/observed[b]-1 for a,b in zip(anchors,anchors[1:]))/10
            return rate,anchors[-1],anchors[0]
    return None


def inflation_rate(observed):
    basis=inflation_basis(observed)
    return basis[0] if basis else None


def inflation_value(observed, month, rate=None):
    if month in observed:return observed[month]
    if observed and month>max(observed) and rate is not None:
        last=max(observed)
        return observed[last]*(1+rate)**((pd.Period(month,'M').ordinal-pd.Period(last,'M').ordinal)/12)
    return None


def housing_estimates(home, rent, fhfa, policy=None):
    """Documented historical comparison estimates only; never persisted or used by training.

    Scale the FHFA index using the earliest shared published Zillow observation.
    Estimate rent before the first published rent month using the mean rent-to-home ratio
    over all months where both observations are published. Do not extrapolate forward,
    bridge unsupported interior gaps, or invent a scale when no overlap exists.
    """
    homes={};rents={}
    overlap=sorted(set(home)&set(fhfa))
    if overlap and home:
        anchor=overlap[0]
        if home[anchor]>0 and fhfa[anchor]>0:
            scale=home[anchor]/fhfa[anchor]
            homes={m:dict(value=v*scale,source='fhfa',method='FHFA index scaled to published Zillow home value',anchor=anchor) for m,v in fhfa.items() if m<min(home) and v>0}
    shared=sorted(m for m in set(home)&set(rent) if home[m]>0 and rent[m]>0)
    if shared:
        ratio=sum(rent[m]/home[m] for m in shared)/len(shared)
        values={m:e['value'] for m,e in homes.items()}|home
        rents={m:dict(value=v*ratio,source='rent',method='Mean published rent-to-home-value ratio',left=shared[0],right=shared[-1]) for m,v in values.items() if m<min(rent) and v>0}
    if policy is not None:
        homes={m:e for m,e in homes.items() if pd.Period(min(home),'M').ordinal-pd.Period(m,'M').ordinal<=policy.backfill_years*12}
        rents={m:e for m,e in rents.items() if pd.Period(min(rent),'M').ordinal-pd.Period(m,'M').ordinal<=policy.backfill_years*12}
    return {'home':homes,'rent':rents}
