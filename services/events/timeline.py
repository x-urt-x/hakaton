"""Diagnostic timelines: preserve intervals and unknown data."""
from dataclasses import dataclass
from common.observation_reader import group_rows

@dataclass
class DeviceTimeline:
    device_id: str
    rows: list
    coverage: list
    gaps: list
    overlap_seconds: float
    unresolved: int
    missing_acoustic: int

    @property
    def covered_seconds(self):
        return sum((b-a).total_seconds() for a,b in self.coverage)


def build_timelines(rows, start, end):
    result = []
    for device, records in group_rows(rows).items():
        intervals = []
        unresolved = missing = 0
        for row in records:
            a, b = row['observation_start_utc'], row['observation_end_utc']
            if row['pulse_type'] is None:
                missing += 1
            if a is None or b is None or b <= a:
                unresolved += 1
                continue
            a, b = max(a, start), min(b, end)
            if a < b:
                intervals.append((a,b))
        merged = []
        overlap = 0.0
        for a,b in sorted(intervals):
            if merged and a <= merged[-1][1]:
                x,y = merged[-1]
                overlap += max(0.0,(min(y,b)-a).total_seconds())
                merged[-1] = (x,max(y,b))
            else:
                merged.append((a,b))
        gaps = []
        cursor = start
        for a,b in merged:
            if cursor < a:
                gaps.append((cursor,a))
            cursor = b
        if cursor < end:
            gaps.append((cursor,end))
        result.append(DeviceTimeline(device,records,merged,gaps,overlap,unresolved,missing))
    return result
