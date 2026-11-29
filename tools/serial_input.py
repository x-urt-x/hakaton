"""USB transport shared by the console and graphical demonstrations."""
from datetime import datetime, timezone
from common.packet_decoder import decode_hex


def handle_line(port, line):
    """Answer clock requests and return a packet, or None for diagnostics."""
    line = line.strip()
    if line == 'RTC?':
        t = datetime.now(timezone.utc)
        port.write(f'{t.year % 100} {t.month} {t.day} {t.hour} {t.minute} {t.second} {t.isoweekday()}\n'.encode('ascii'))
    elif line == 'TIME?':
        t = datetime.now(timezone.utc)
        ms = (t.minute * 60 + t.second) * 1000 + t.microsecond // 1000
        port.write(f'{ms}\n'.encode('ascii'))
    elif len(line) == 40:
        try:
            return decode_hex(line)
        except ValueError:
            pass
    return None
