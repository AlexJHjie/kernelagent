"""Primary and paired secondary endpoints for complete five-score rows."""
from .sota import METRICS

FIELD = 'Repair completeness'


def strict(row):
    scores = [int(row[k]) for k in METRICS]
    return min(scores)>=8 and sum(scores)>=45


def rate(n,d):
    return f'{n}/{d} ({n/d:.2%})' if d else 'N/A'


def diagnostic(pairs):
    pairs = list(pairs)
    low = [(a,b) for a,b in pairs if int(a[FIELD])<8]
    improved = sum(int(b[FIELD])>=8 for a,b in low)
    dropped = sum(int(a[FIELD])>=8>int(b[FIELD]) for a,b in pairs)
    return [len(pairs),rate(sum(strict(a) for a,b in pairs),len(pairs)),
            rate(sum(strict(b) for a,b in pairs),len(pairs)),
            rate(improved,len(low)),dropped]


HEADER = ['Scored pairs','Baseline strict pass rate','Candidate strict pass rate','Completeness improvement rate','Completeness dropped below 8']
