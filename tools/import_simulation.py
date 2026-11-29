"""One-shot JSONL importer. Run from the repository root."""
import argparse
import json
import math
from datetime import datetime, timedelta, timezone
from pathlib import Path

from common.database import connect, DEFAULT_CONFIG
from common.packet_decoder import decode
from common.observation_importer import import_observation, resolve_start_utc, utc

DEFAULT_INPUT = Path('simulator/output/packets.jsonl')


def to_wgs84(position, latitude, longitude):
    # Local tangent approximation on the WGS84 ellipsoid: X east, Y north.
    x, y, z = map(float, position)
    if not all(map(math.isfinite, (x, y, z, latitude, longitude))):
        raise ValueError('Non-finite coordinates')
    phi = math.radians(latitude)
    if not -90 < latitude < 90 or not -180 <= longitude <= 180:
        raise ValueError('Invalid origin; poles are not supported')
    a, e2 = 6378137.0, 6.6943799901413165e-3
    w = math.sqrt(1 - e2 * math.sin(phi)**2)
    n, m = a / w, a * (1 - e2) / w**3
    lat = latitude + math.degrees(y / m)
    lon = (longitude + math.degrees(x / (n * math.cos(phi))) + 180) % 360 - 180
    if not -90 <= lat <= 90:
        raise ValueError('Position outside local coordinate approximation')
    return lat, lon, z


def read_packets(path, latitude, longitude, session_id):
    packets, skipped = [], 0
    with Path(path).open(encoding='utf-8-sig') as source:
        for line_no, line in enumerate(source, 1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
                payload = bytes.fromhex(row['payload_hex'])
                data = decode(payload)
                receipt = utc(row['message_date_utc'])
                interval = int(row['interval_ms'])
                if interval <= 0:
                    raise ValueError('Invalid interval_ms')
                start = resolve_start_utc(data['start_time_ms'], receipt, interval, 3599999)
                lat, lon, altitude = to_wgs84(row['simulated_position_m'], latitude, longitude)
                meta = {'source': 'simulation', 'session_id': session_id, 'device_id': row['device_id'],
                        'message_uid': row.get('message_uid'), 'protocol_version': 1,
                        'interval_ms': interval, 'message_date_utc': receipt,
                        'observation_start_utc': start,
                        'position_date_utc': start + timedelta(milliseconds=interval / 2),
                        'latitude': lat, 'longitude': lon, 'altitude_m': altitude}
                packets.append((line_no, payload, meta))
            except (ValueError, KeyError, TypeError, OverflowError) as exc:
                skipped += 1
                print(f'Skipped line {line_no}: {exc}')
    return packets, skipped


def start_hour(value):
    try:
        # Accept YYYY-MM-DDTHH or a timezone-aware ISO hour.
        if len(value) == 13:
            value += ':00:00+00:00'
        dt = utc(value)
        if dt.minute or dt.second or dt.microsecond:
            raise ValueError('Expected a whole UTC hour')
        return dt
    except (ValueError, TypeError) as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('path', nargs='?', type=Path, default=DEFAULT_INPUT, help=f'JSONL path (default: {DEFAULT_INPUT})')
    cli.add_argument('--session-id', type=int, required=True, help='ID of the imported data set')
    cli.add_argument('-r', '--replace', action='store_true', help='Replace the existing simulation session')
    cli.add_argument('--start-hour', type=start_hour, default=None, help='Target UTC hour, e.g. 2026-11-29T12 (default: current UTC hour)')
    cli.add_argument('--latitude', type=float, default=0.0, help='Origin latitude (default: 0)')
    cli.add_argument('--longitude', type=float, default=0.0, help='Origin longitude (default: 0)')
    cli.add_argument('--config', type=Path, default=DEFAULT_CONFIG, help='Database .env file (default: database/.env)')
    args = cli.parse_args()
    target = args.start_hour or datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    try:
        to_wgs84((0, 0, 0), args.latitude, args.longitude)
        if not -(2**63) <= args.session_id < 2**63:
            raise ValueError('session-id outside bigint range')
        packets, skipped = read_packets(args.path, args.latitude, args.longitude, args.session_id)
        if not packets:
            raise ValueError('No readable packets; database not modified')
        earliest = min(m['observation_start_utc'] for _, _, m in packets)
        latest = max(m['observation_start_utc'] for _, _, m in packets)
        if latest - earliest >= timedelta(hours=1):
            raise ValueError('Simulation exceeds the supported one-hour start-time span')
        delta = target - earliest.replace(minute=0, second=0, microsecond=0)
        from psycopg import DataError, IntegrityError
        imported = duplicates = 0
        with connect(args.config) as conn:
            # A file is an atomic data set; individual packets use savepoints.
            # This also prevents a failed replacement from deleting old data.
            with conn.transaction():
                exists = conn.execute('SELECT 1 FROM observations WHERE source = %s AND session_id = %s LIMIT 1', ('simulation', args.session_id)).fetchone()
                if exists and not args.replace:
                    raise ValueError('simulation session_id already exists; use -r to replace')
                if exists:
                    conn.execute('DELETE FROM observations WHERE source = %s AND session_id = %s', ('simulation', args.session_id))
                for line_no, payload, meta in packets:
                    for key in ('message_date_utc', 'observation_start_utc', 'position_date_utc'):
                        meta[key] += delta
                    try:
                        result = import_observation(conn, payload, meta)
                        if result is None:
                            duplicates += 1
                        else:
                            imported += 1
                    except (ValueError, KeyError, TypeError, OverflowError, DataError, IntegrityError) as exc:
                        skipped += 1
                        print(f'Skipped line {line_no}: {exc}')
                if imported == 0:
                    raise ValueError('No observations imported; transaction rolled back')
        print(f'Source: simulation; session ID: {args.session_id}; UTC hour: {target.isoformat()}')
        print(f'Total: {imported + duplicates + skipped}; imported: {imported}; duplicates: {duplicates}; skipped: {skipped}')
    except (OSError, ValueError, KeyError, ImportError) as exc:
        cli.exit(1, f'Import failed: {exc}\n')
    except Exception as exc:
        # Connection/schema failures stop the import and roll back the file.
        cli.exit(1, f'Import failed: {exc}\n')


if __name__ == '__main__':
    main()
