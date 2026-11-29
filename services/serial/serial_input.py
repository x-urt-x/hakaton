"""USB framing and clock synchronization shared by Serial applications."""
from datetime import datetime, timezone

_HEX = frozenset('0123456789abcdefABCDEF')


def handle_raw_line(port, line):
    """Answer clock requests and return 20 wire bytes, or None for diagnostics."""
    line = line.strip()
    if line == 'RTC?':
        t = datetime.now(timezone.utc)
        port.write(f'{t.year % 100} {t.month} {t.day} {t.hour} {t.minute} {t.second} {t.isoweekday()}\n'.encode('ascii'))
    elif line == 'TIME?':
        t = datetime.now(timezone.utc)
        ms = (t.minute * 60 + t.second) * 1000 + t.microsecond // 1000
        port.write(f'{ms}\n'.encode('ascii'))
    elif len(line) == 40 and all(c in _HEX for c in line):
        return bytes.fromhex(line)
    return None
