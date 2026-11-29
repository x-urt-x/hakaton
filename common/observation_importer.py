"""Convert wire observations into database rows and save them atomically."""
from datetime import datetime, timedelta, timezone
from .packet_decoder import decode


def utc(value):
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError('Expected timezone-aware timestamp')
    return value.astimezone(timezone.utc)


def resolve_start_utc(start_ms, receipt, interval_ms, max_delay_ms=None, clock_tolerance_ms=0):
    """Resolve modulo-hour time only when a delivery bound is supplied."""
    if not 0 <= start_ms < 3600000:
        raise ValueError('Invalid start_time_ms')
    if max_delay_ms is None:
        return None
    if not 0 <= max_delay_ms < 3600000:
        raise ValueError('max_delay_ms must be in [0, 3600000)')
    if not 0 <= clock_tolerance_ms < 3600000 - max_delay_ms:
        raise ValueError('Delivery bound plus clock tolerance must be less than one hour')
    latest = utc(receipt) - timedelta(milliseconds=interval_ms)
    upper = latest + timedelta(milliseconds=clock_tolerance_ms)
    candidate = upper.replace(minute=0, second=0, microsecond=0) + timedelta(milliseconds=start_ms)
    if candidate > upper:
        candidate -= timedelta(hours=1)
    if latest - candidate > timedelta(milliseconds=max_delay_ms):
        raise ValueError('Observation time inconsistent with delivery bound')
    return candidate


def _shift(start, ms):
    return None if start is None or ms is None else start + timedelta(milliseconds=ms)


def _shares(data, prefix=''):
    low, mid = data['low_share'], data['mid_share']
    if low + mid > 63:
        raise ValueError('Invalid spectral shares')
    return {prefix + 'low_share': low / 63, prefix + 'mid_share': mid / 63,
            prefix + 'high_share': (63 - low - mid) / 63}


def _frequency(code):
    return code * 62.5 if code else None


def _duration_bounds(code):
    return (0 if code == 0 else 16 << (code - 1), None if code == 7 else 16 << code)


def _slow_peak(slow, interval, step):
    # Recover the sampled timestamp using the same rules as reconstruction.py.
    times = list(range(0, interval, 256)) + [interval]
    candidates = [t for t in times if (t + step // 2) // step == slow['peak_offset']]
    if candidates and candidates[0] == 0 and slow['peak_level'] == slow['start_level']:
        return 0
    if candidates and candidates[-1] == interval and slow['peak_level'] == slow['end_level']:
        return interval
    return min(times, key=lambda t: abs(t - slow['peak_offset'] * step))


def parse_observation(payload, metadata):
    """Return table rows in working units without accessing PostgreSQL."""
    payload = bytes(payload)
    decoded = decode(payload)
    sensor_type = decoded['sensor_type']
    start_ms = decoded['start_time_ms']
    if not 0 <= start_ms < 3600000:
        raise ValueError('Invalid start_time_ms')
    interval = int(metadata['interval_ms'])
    if interval <= 0 or (sensor_type == 0 and interval > 180000):
        raise ValueError('Invalid interval_ms')
    if metadata.get('protocol_version', 1) != 1:
        raise ValueError('Unsupported protocol_version')
    receipt = utc(metadata['message_date_utc'])
    tolerance = metadata.get('clock_tolerance_ms', 0)
    if not isinstance(tolerance, int) or not 0 <= tolerance < 3600000:
        raise ValueError('Invalid clock_tolerance_ms')
    start = metadata.get('observation_start_utc')
    if start is not None:
        start = utc(start)
        actual_ms = (start.minute * 60 + start.second) * 1000 + start.microsecond // 1000
        if actual_ms != start_ms or start.microsecond % 1000:
            raise ValueError('Absolute observation time disagrees with payload')
    else:
        start = resolve_start_utc(start_ms, receipt, interval, metadata.get('max_delay_ms'), tolerance)
    end = _shift(start, interval)
    if end is not None and end > receipt + timedelta(milliseconds=tolerance):
        raise ValueError('Observation ends after receipt')
    device = metadata['device_id']
    if not isinstance(device, str) or not device.strip():
        raise ValueError('Invalid device_id')
    source = metadata.get('source')
    session_id = metadata.get('session_id')
    if not isinstance(source, str) or not source.strip() or source != source.strip():
        raise ValueError('Invalid source')
    if type(session_id) is not int or not -(2**63) <= session_id < 2**63:
        raise ValueError('Invalid session_id (expected bigint)')
    position_date = metadata.get('position_date_utc')
    rows = {'observations': {
        'source': source, 'session_id': session_id, 'device_id': device,
        'sensor_type': sensor_type, 'protocol_version': 1,
        'message_uid': metadata.get('message_uid'), 'message_date_utc': receipt,
        'observation_start_utc': start, 'observation_end_utc': end,
        'interval_ms': interval, 'payload': payload,
        'position_date_utc': utc(position_date) if position_date is not None else None,
        'latitude': metadata.get('latitude'), 'longitude': metadata.get('longitude'),
        'altitude_m': metadata.get('altitude_m'),
        'position_error_radius_m': metadata.get('position_error_radius_m'),
    }}
    if sensor_type in (1, 2):
        # Only the placeholder template identifier is currently defined.
        rows[('radiation' if sensor_type == 1 else 'gnss')] = {'template_id': (payload[3] >> 3) & 15}
        return rows
    if sensor_type != 0:
        return rows
    slow, pulse = decoded['slow_envelope'], decoded['impulse_block']
    step = 16 if interval <= 65520 else 48
    peak = _slow_peak(slow, interval, step)
    if slow['peak_level'] < max(slow['start_level'], slow['end_level']):
        raise ValueError('Invalid slow peak level')
    def crossing(key, sign):
        width = slow[key]
        if width == 4095:
            return None
        offset = peak + sign * width * step
        # A rounded offset can extend beyond an endpoint by half a code.
        if -step / 2 <= offset <= interval + step / 2:
            return _shift(start, max(0, min(interval, offset)))
        return None
    rows['acoustic'] = {
        'pulse_type': pulse['type'], 'clipping': bool(decoded['clipping']),
        'slow_start_level': 2 * slow['start_level'], 'slow_end_level': 2 * slow['end_level'],
        'slow_peak_level': 2 * slow['peak_level'], 'slow_peak_utc': _shift(start, peak),
        'slow_left_utc': crossing('width_left', -1), 'slow_right_utc': crossing('width_right', 1),
        **_shares(slow, 'slow_'),
    }
    def pulse_offset(key):
        offset = pulse[key] * step
        if offset > interval + step / 2:
            raise ValueError('Pulse offset outside observation')
        return min(interval, offset)
    kind = pulse['type']
    if kind == 'single':
        offset = pulse_offset('peak_offset')
        rows['pulse_single'] = {
            'peak_utc': _shift(start, offset),
            'start_utc': _shift(start, max(0, offset - pulse['attack_time'] * 16)),
            'end_utc': _shift(start, min(interval, offset + pulse['decay_time'] * 16)),
            'peak_level': 2 * pulse['peak_level'], 'duration_ms': pulse['duration'] * 16 or None,
            'dominant_frequency_hz': _frequency(pulse['dominant_frequency']), **_shares(pulse),
        }
    elif kind == 'dual':
        row = {'extra_count': pulse['extra_count']}
        for i in (1, 2):
            lower, upper = _duration_bounds(pulse[f'duration_{i}'])
            row.update({f'peak_{i}_utc': _shift(start, pulse_offset(f'peak_offset_{i}')),
                        f'peak_level_{i}': 2 * pulse[f'peak_level_{i}'],
                        f'dominant_frequency_{i}_hz': _frequency(pulse[f'dominant_frequency_{i}']),
                        f'duration_{i}_min_ms': lower, f'duration_{i}_max_ms': upper})
        rows['pulse_dual'] = row
    elif kind == 'periodic':
        if pulse['impulse_count'] == 0:
            raise ValueError('Invalid periodic impulse count')
        rows['pulse_periodic'] = {
            'first_peak_utc': _shift(start, pulse_offset('first_peak_offset')),
            'mean_period_ms': pulse['mean_period'] * 16 or None,
            'impulse_count': pulse['impulse_count'], 'mean_peak_level': 2 * pulse['mean_peak_level'],
            'period_jitter': pulse['period_jitter'] / 255,
            'mean_duration_ms': pulse['mean_duration'] * 16 or None,
            'dominant_frequency_hz': _frequency(pulse['dominant_frequency']),
        }
    return rows


def insert_observation(conn, rows):
    """Insert prepared rows; caller provides a transaction. None means duplicate."""
    from psycopg import sql
    tables = ('observations', 'acoustic', 'radiation', 'gnss', 'pulse_single', 'pulse_dual', 'pulse_periodic')
    observation_id = None
    for table in tables:
        if table not in rows:
            continue
        row = dict(rows[table])
        if table != 'observations':
            row['id'] = observation_id
        query = sql.SQL('INSERT INTO {} ({}) VALUES ({})').format(
            sql.Identifier(table), sql.SQL(', ').join(map(sql.Identifier, row)),
            sql.SQL(', ').join(sql.Placeholder() for _ in row))
        if table == 'observations':
            query += sql.SQL(' ON CONFLICT (source, session_id, device_id, message_uid) WHERE message_uid IS NOT NULL DO NOTHING RETURNING id')
            result = conn.execute(query, tuple(row.values())).fetchone()
            if result is None:
                return None
            observation_id = result[0]
        else:
            conn.execute(query, tuple(row.values()))
    return observation_id


def import_observation(conn, payload, metadata):
    """Import one observation atomically using the caller's connection."""
    rows = parse_observation(payload, metadata)
    with conn.transaction():
        return insert_observation(conn, rows)
