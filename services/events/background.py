"""Descriptive common-mode comparison of stored acoustic summaries."""
from collections import defaultdict
from dataclasses import dataclass
import numpy as np
from common.reconstruction import reconstruct_stored_envelope

MIN_DEVICES = 3
BANDS = ('slow_low_share', 'slow_mid_share', 'slow_high_share')


@dataclass
class BackgroundInterval:
    start: object
    end: object
    seconds: np.ndarray
    level: np.ndarray
    shares: object
    device_count: int
    spectrum_count: int
    original: dict
    original_shares: dict


@dataclass
class BackgroundModel:
    intervals: list
    insufficient_intervals: int
    skipped_rows: int
    excluded_clipping: int
    excluded_duplicates: int


def _shares(row):
    values = [row.get(key) for key in BANDS]
    if any(v is None for v in values):
        return None
    a = np.asarray(values, dtype=float)
    if not np.all(np.isfinite(a)) or np.any(a < 0) or a.sum() <= 0:
        return None
    return a / a.sum()


def build_background(timelines, start, end):
    """Use exactly matching observation intervals; never fill missing packets."""
    groups = defaultdict(lambda: defaultdict(list))
    skipped = clipped = duplicates = insufficient = 0
    for timeline in timelines:
        for row in timeline.rows:
            a = row.get('observation_start_utc')
            b = row.get('observation_end_utc')
            if a is None or b is None or b <= a or b <= start or a >= end:
                skipped += 1
                continue
            groups[a, b][timeline.device_id].append(row)
    result = []
    for (a, b), devices in sorted(groups.items()):
        lo = (max(a, start) - a).total_seconds()
        hi = (min(b, end) - a).total_seconds()
        curves, spectra, eligible = {}, {}, []
        for device, records in sorted(devices.items()):
            if len(records) != 1:
                duplicates += len(records)
                continue
            row = records[0]
            x, y = reconstruct_stored_envelope(row)
            if not len(x) or not np.all(np.isfinite(y)) or np.any(y < 0):
                skipped += 1
                continue
            curves[device] = (x, y)
            share = _shares(row)
            if share is not None:
                spectra[device] = share
            if row.get('clipping'):
                clipped += 1
            else:
                eligible.append(device)
        if not curves:
            insufficient += 1
            continue
        # Union of reconstruction knots, restricted to the processing window.
        t = np.unique(np.concatenate(([lo, hi], *(x[(x > lo) & (x < hi)] for x, _ in curves.values()))))
        original = {key: np.interp(t, x, y) for key, (x, y) in curves.items()}
        if len(eligible) >= MIN_DEVICES:
            level = np.median(np.stack([original[key] for key in eligible]), axis=0)
        else:
            level = np.full(t.shape, np.nan)
            insufficient += 1
        valid_spectra = [spectra[key] for key in eligible if key in spectra]
        if len(valid_spectra) >= MIN_DEVICES:
            shares = np.median(np.stack(valid_spectra), axis=0)
            shares = shares / shares.sum() if shares.sum() > 0 else None
        else:
            shares = None
        result.append(BackgroundInterval(max(a, start), min(b, end),
                                         t - lo, level, shares, len(eligible),
                                         len(valid_spectra), original, spectra))
    return BackgroundModel(result, insufficient, skipped, clipped, duplicates)
