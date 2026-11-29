"""Route stored summaries without analyzing signal shape."""
from dataclasses import dataclass


PULSE_KINDS = ('single', 'dual', 'periodic')


def stored_pulse_blocks(row):
    """Use joined child-table IDs, not inferred signal characteristics."""
    return tuple(kind for kind in PULSE_KINDS
                 if row.get(f'{kind}_block_id') is not None)


@dataclass
class DeviceStreams:
    device_id: str
    slow: list
    impulses: list
    invalid_interval: int = 0
    missing_slow: int = 0


def build_streams(timelines, start, end, log=None):
    result = {}
    for timeline in timelines:
        item = DeviceStreams(timeline.device_id, [], [])
        for row in timeline.rows:
            a = row.get('observation_start_utc')
            b = row.get('observation_end_utc')
            if a is None or b is None or b <= a or b <= start or a >= end:
                item.invalid_interval += 1
                continue
            if all(row.get(key) is not None for key in (
                'slow_start_level', 'slow_end_level', 'slow_peak_level'
            )):
                item.slow.append(row)
            else:
                item.missing_slow += 1
            blocks = stored_pulse_blocks(row)
            if blocks:
                item.impulses.append(row)
            declared = row.get('pulse_type')
            expected = (declared,) if declared in PULSE_KINDS else ()
            if log is not None and (declared not in (*PULSE_KINDS, 'none') or blocks != expected):
                log(f'STREAM_WARNING device={timeline.device_id} '
                    f'row_id={row.get("id")} pulse_type={declared!r} blocks={blocks}')
        result[timeline.device_id] = item
    return result
