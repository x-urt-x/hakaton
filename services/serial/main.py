"""Continuously receive observations from one USB Serial device into PostgreSQL."""
import argparse
from datetime import datetime, timezone
import re
import sys

from common.database import connect, DEFAULT_CONFIG
from common.observation_importer import import_observation
from .serial_input import handle_raw_line

READY = re.compile(r'^READY\b.*\binterval=(\d+)\s+ms\b')
MAX_LINE_BYTES = 4096


def read_lines(port):
    """Keep incomplete lines across Serial timeouts; discard oversized lines."""
    buffer = bytearray()
    dropping = False
    while True:
        chunk = port.readline(MAX_LINE_BYTES)
        if not chunk:
            continue
        complete = chunk.endswith(b'\n')
        if not dropping:
            buffer.extend(chunk)
            if len(buffer) > MAX_LINE_BYTES:
                buffer.clear()
                dropping = True
        if complete:
            if not dropping:
                yield buffer.decode('ascii', errors='replace').strip()
            else:
                print('SERIAL_WARNING oversized line discarded', file=sys.stderr, flush=True)
            buffer.clear()
            dropping = False


def run(port, conn, args):
    interval = args.interval_ms
    for line in read_lines(port):
        receipt = datetime.now(timezone.utc)
        if not line:
            continue
        payload = handle_raw_line(port, line)
        if payload is None:
            match = READY.match(line)
            if match:
                announced = int(match.group(1))
                if not 1 <= announced <= 180000:
                    raise ValueError(f'Unsupported firmware interval: {announced}')
                if announced != interval:
                    print(f'INTERVAL {interval} -> {announced} ms', flush=True)
                    interval = announced
            if line not in ('RTC?', 'TIME?'):
                print(line, flush=True)
            continue
        metadata = {
            'device_id': args.device_id,
            'source': 'serial',
            'session_id': args.session_id,
            'message_date_utc': receipt,
            'interval_ms': interval,
            'max_delay_ms': args.max_delay_ms,
            'clock_tolerance_ms': args.clock_tolerance_ms,
        }
        try:
            observation_id = import_observation(conn, payload, metadata)
        except ValueError as exc:
            print(f'PACKET_REJECTED utc={receipt.isoformat()} hex={payload.hex()} reason={exc}',
                  file=sys.stderr, flush=True)
            continue
        except Exception:
            print(f'IMPORT_FAILED utc={receipt.isoformat()} hex={payload.hex()}',
                  file=sys.stderr, flush=True)
            raise
        if observation_id is None:
            print(f'DUPLICATE device={args.device_id}', flush=True)
        else:
            print(f'IMPORTED id={observation_id} device={args.device_id} '
                  f'utc={receipt.isoformat()} interval_ms={interval}', flush=True)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('port', help='Serial port, e.g. COM3 or /dev/ttyUSB0')
    p.add_argument('--session-id', type=int, required=True, help='Session ID (bigint)')
    p.add_argument('--device-id', required=True, help='Stable device identifier')
    p.add_argument('--interval-ms', type=int, default=60000,
                   help='Initial interval until firmware READY message (default: 60000)')
    p.add_argument('--max-delay-ms', type=int, default=300000,
                   help='Maximum observation delivery delay (default: 300000)')
    p.add_argument('--clock-tolerance-ms', type=int, default=5000,
                   help='Allowed device-clock lead over receipt (default: 5000)')
    p.add_argument('--config', default=DEFAULT_CONFIG, help='Database .env path')
    args = p.parse_args(argv)
    if not -(2**63) <= args.session_id < 2**63:
        p.error('--session-id outside bigint range')
    if not args.device_id.strip():
        p.error('--device-id must not be empty')
    if not 1 <= args.interval_ms <= 180000:
        p.error('--interval-ms must be in [1, 180000]')
    if min(args.max_delay_ms, args.clock_tolerance_ms) < 0 or args.max_delay_ms + args.clock_tolerance_ms >= 3600000:
        p.error('Delay plus clock tolerance must be nonnegative and less than one hour')
    try:
        import serial
        with connect(args.config) as conn:
            with serial.Serial(args.port, 115200, timeout=1, write_timeout=1) as port:
                print(f'CONNECTED source=serial session_id={args.session_id} port={args.port} device={args.device_id} interval_ms={args.interval_ms}', flush=True)
                run(port, conn, args)
    except KeyboardInterrupt:
        print('STOPPED', flush=True)
    except Exception as exc:
        print(f'ERROR: {exc}', file=sys.stderr, flush=True)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
