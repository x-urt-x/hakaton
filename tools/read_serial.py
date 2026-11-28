"""Console USB demonstration. Run from the repository root."""
import argparse
import json
from .serial_input import handle_line


def main():
    import serial
    p = argparse.ArgumentParser()
    p.add_argument('port')
    args = p.parse_args()
    with serial.Serial(args.port, 115200, timeout=2) as port:
        while True:
            line = port.readline().decode('ascii', errors='replace').strip()
            result = handle_line(port, line)
            if result is not None:
                packet, decoded = result
                print(json.dumps({'payload_hex': packet.hex(), 'decoded': decoded}, ensure_ascii=False), flush=True)
            elif line and line not in ('RTC?', 'TIME?'):
                print(line, flush=True)


if __name__ == '__main__':
    main()
