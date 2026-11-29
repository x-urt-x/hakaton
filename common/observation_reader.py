"""Read normalized observations without decoding payloads."""
import argparse
from collections import defaultdict
from datetime import datetime, timezone
from common.database import connect

def utc_arg(value):
    try:
        value = datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError as exc:
        raise argparse.ArgumentTypeError('Expected ISO 8601 UTC timestamp') from exc
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def load_rows(args):
    from psycopg.rows import dict_row
    clauses = ['o.source = %s', 'o.session_id = %s', 'o.sensor_type = 0']
    params = [args.source, args.session_id]
    if args.start is not None:
        clauses.append('o.observation_end_utc > %s')
        params.append(args.start)
    if args.end is not None:
        clauses.append('o.observation_start_utc < %s')
        params.append(args.end)
    if args.device is not None:
        clauses.append('o.device_id = %s')
        params.append(args.device)
    sql = '''SELECT o.id, o.device_id, o.observation_start_utc, o.observation_end_utc,
                    o.message_date_utc, o.interval_ms,
                    o.position_date_utc, o.latitude, o.longitude, o.altitude_m, o.position_error_radius_m,
                    a.slow_start_level, a.slow_end_level, a.slow_peak_level,
                    a.slow_peak_utc, a.slow_left_utc, a.slow_right_utc,
                    a.slow_low_share, a.slow_mid_share, a.slow_high_share,
                    a.pulse_type, a.clipping,
                    ps.id AS single_block_id, pd.id AS dual_block_id, pp.id AS periodic_block_id,
                    ps.peak_utc AS single_peak_utc, ps.peak_level AS single_peak_level,
                    ps.dominant_frequency_hz AS single_dominant_frequency_hz,
                    ps.low_share AS single_low_share, ps.mid_share AS single_mid_share,
                    ps.high_share AS single_high_share,
                    pd.peak_1_utc AS dual_peak_1_utc, pd.peak_level_1 AS dual_peak_level_1,
                    pd.peak_2_utc AS dual_peak_2_utc, pd.peak_level_2 AS dual_peak_level_2,
                    pd.dominant_frequency_1_hz AS dual_dominant_frequency_1_hz,
                    pd.dominant_frequency_2_hz AS dual_dominant_frequency_2_hz,
                    pp.first_peak_utc, pp.mean_period_ms, pp.impulse_count, pp.mean_peak_level
             FROM observations o LEFT JOIN acoustic a ON a.id = o.id
             LEFT JOIN pulse_single ps ON ps.id = o.id
             LEFT JOIN pulse_dual pd ON pd.id = o.id
             LEFT JOIN pulse_periodic pp ON pp.id = o.id
             WHERE ''' + ' AND '.join(clauses) + '''
             ORDER BY o.device_id, o.observation_start_utc NULLS LAST, o.id'''
    with connect(args.config) as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute('SET default_transaction_read_only = on')
            cur.execute('SET statement_timeout = 10000')
            cur.execute(sql, params)
            return cur.fetchall()



def load_session_bounds(args):
    """Return the bounds of timed acoustic observations in the selected session."""
    sql = """SELECT MIN(observation_start_utc), MAX(observation_end_utc)
             FROM observations
             WHERE source = %s AND session_id = %s AND sensor_type = 0
               AND observation_start_utc IS NOT NULL
               AND observation_end_utc > observation_start_utc"""
    with connect(args.config) as conn:
        with conn.cursor() as cur:
            cur.execute('SET default_transaction_read_only = on')
            cur.execute('SET statement_timeout = 10000')
            cur.execute(sql, (args.source, args.session_id))
            return cur.fetchone()


def group_rows(rows):
    groups = defaultdict(list)
    for row in rows:
        groups[row['device_id']].append(row)
    return dict(sorted(groups.items()))


