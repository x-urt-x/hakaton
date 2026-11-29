"""Measured device topology for network diagnostics."""
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from itertools import combinations
from math import atan2, cos, degrees, radians, sin, sqrt
from .drift import DriftModel, Position

EARTH_RADIUS_M = 6371008.8


@dataclass(frozen=True)
class NetworkEdge:
    a: str
    b: str
    distance_m: float
    bearing_ab_deg: float | None
    bearing_ba_deg: float | None


@dataclass
class NetworkSnapshot:
    time: datetime
    positions: dict[str, Position]
    unknown: tuple[str, ...]
    ambiguous: tuple[str, ...]
    edges: list[NetworkEdge]


@dataclass
class NetworkGraph:
    devices: tuple[str, ...]
    snapshots: list[NetworkSnapshot]


def geometry(a, b):
    """Horizontal great-circle distance and initial bearings, north = 0 degrees."""
    p, q = radians(a.latitude), radians(b.latitude)
    dl = radians((b.longitude - a.longitude + 180) % 360 - 180)
    h = sin((q-p)/2)**2 + cos(p)*cos(q)*sin(dl/2)**2
    h = min(1.0, max(0.0, h))
    d = 2 * EARTH_RADIUS_M * atan2(sqrt(h), sqrt(1-h))
    def bearing(p, q, dl):
        y = sin(dl)*cos(q)
        x = cos(p)*sin(q)-sin(p)*cos(q)*cos(dl)
        if abs(x)+abs(y) < 1e-14:
            return None
        return degrees(atan2(y,x)) % 360
    return NetworkEdge(a.device_id, b.device_id, d,
                       bearing(p,q,dl), bearing(q,p,-dl))


def build_network(drift: DriftModel) -> NetworkGraph:
    devices = tuple(sorted(drift.positions))
    grouped = defaultdict(lambda: defaultdict(list))
    for key, positions in drift.positions.items():
        for p in positions:
            grouped[p.time][key].append(p)
    snapshots = []
    for stamp, records in sorted(grouped.items()):
        positions = {}
        ambiguous = []
        for key, points in sorted(records.items()):
            # Accept duplicate identical coordinates; never select conflicting measurements.
            if len({(p.latitude,p.longitude,p.altitude_m) for p in points}) != 1:
                ambiguous.append(key)
            else:
                positions[key] = min(points,key=lambda p:p.observation_id)
        unknown = tuple(key for key in devices if key not in positions)
        edges = [geometry(a,b) for a,b in combinations(positions.values(),2)]
        snapshots.append(NetworkSnapshot(stamp, positions, unknown, tuple(ambiguous), edges))
    return NetworkGraph(devices,snapshots)
