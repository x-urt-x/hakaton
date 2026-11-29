"""Measured position and motion diagnostics; no position prediction."""
from collections import defaultdict
from dataclasses import dataclass
from math import cos, radians, sin, sqrt, isfinite, hypot
from statistics import median
from datetime import datetime


@dataclass(frozen=True)
class Position:
    device_id: str
    time: datetime
    latitude: float
    longitude: float
    altitude_m: float | None
    observation_id: int
    status: str = 'Measured'


@dataclass(frozen=True)
class Motion:
    device_id: str
    start: datetime
    end: datetime
    east_mps: float
    north_mps: float
    up_mps: float | None

    @property
    def speed_mps(self):
        return hypot(self.east_mps, self.north_mps)


@dataclass(frozen=True)
class DriftSample:
    start: datetime
    end: datetime
    east_mps: float
    north_mps: float
    device_count: int

    @property
    def speed_mps(self):
        return hypot(self.east_mps, self.north_mps)


@dataclass
class DriftModel:
    positions: dict
    motions: dict
    common_drift: list
    unknown_counts: dict
    skipped_pairs: dict


def measured_position(row, start, end):
    stamp = row.get('position_date_utc')
    lat, lon, alt = (row.get(k) for k in ('latitude', 'longitude', 'altitude_m'))
    if stamp is None or not start <= stamp < end or lat is None or lon is None:
        return None
    try:
        lat, lon = float(lat), float(lon)
        if not (isfinite(lat) and isfinite(lon) and -90 <= lat <= 90 and -180 <= lon <= 180):
            return None
        alt = float(alt) if alt is not None else None
        if alt is not None and not isfinite(alt):
            alt = None
    except (ValueError, TypeError, OverflowError):
        return None
    return Position(row['device_id'], stamp, lat, lon, alt, row['id'])


def measured_motion(a, b):
    """Mean horizontal motion over a short pair of measured WGS84 positions."""
    dt = (b.time - a.time).total_seconds()
    if dt <= 0:
        return None
    phi = radians((a.latitude + b.latitude) / 2)
    eccentricity2 = 6.6943799901413165e-3
    w = sqrt(1 - eccentricity2 * sin(phi)**2)
    n = 6378137.0 / w
    m = 6378137.0 * (1 - eccentricity2) / w**3
    dlon = (b.longitude - a.longitude + 180) % 360 - 180
    east = radians(dlon) * n * cos(phi) / dt
    north = radians(b.latitude - a.latitude) * m / dt
    up = ((b.altitude_m - a.altitude_m) / dt
          if a.altitude_m is not None and b.altitude_m is not None else None)
    return Motion(a.device_id, a.time, b.time, east, north, up)


def build_drift(timelines, start, end):
    positions, motions, unknown, skipped = {}, {}, {}, {}
    grouped = defaultdict(list)
    for timeline in timelines:
        device = timeline.device_id
        records = sorted(timeline.rows, key=lambda row: (
            row['observation_start_utc'] is None,
            row['observation_start_utc'] or end, row['id']))
        positions[device], motions[device] = [], []
        unknown[device] = skipped[device] = 0
        previous_row = previous = None
        for row in records:
            p = measured_position(row, start, end)
            if p is None:
                unknown[device] += 1
            else:
                positions[device].append(p)
            if previous_row is not None:
                # No velocity spanning an observation gap or overlap.
                contiguous = (previous_row['observation_end_utc'] is not None
                              and previous_row['observation_end_utc'] == row['observation_start_utc'])
                motion = measured_motion(previous, p) if contiguous and previous and p else None
                if motion is None:
                    skipped[device] += 1
                else:
                    motions[device].append(motion)
                    grouped[(motion.start, motion.end)].append(motion)
            previous_row, previous = row, p
    common = []
    for (a, b), values in sorted(grouped.items()):
        # Equal measured time intervals only; no resampling or extrapolation.
        by_device = {v.device_id: v for v in values}
        if len(by_device) < 2:
            continue
        values = list(by_device.values())
        common.append(DriftSample(a, b, median(v.east_mps for v in values),
                                  median(v.north_mps for v in values), len(values)))
    return DriftModel(positions, motions, common, unknown, skipped)
