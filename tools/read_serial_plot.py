"""Serial and offline HEX inputs for the common packet viewer."""
import argparse
from datetime import datetime, timezone
import tkinter as tk
from common.packet_decoder import decode_hex
from common.packet_viewer import PacketViewer
from .serial_input import handle_line


class SerialApp:
    def __init__(self, root, port, interval_ms):
        self.root, self.port, self.interval_ms = root, port, interval_ms
        self.packets = []
        self.buffer = bytearray()
        self.viewer = PacketViewer(root, on_open_hex=self.open_hex)
        self.viewer.status.configure(text='Serial connected' if port else 'Offline: paste a HEX packet')
        root.protocol('WM_DELETE_WINDOW', self.close)
        root.after(30, self.poll)

    def close(self):
        if self.port is not None:
            self.port.close()
        self.root.destroy()

    def add(self, packet, decoded, source):
        # The local sequence axis is nominal; it is not a recovered UTC clock.
        t = len(self.packets) * self.interval_ms / 1000
        row = {'payload_hex': packet.hex(), 'interval_ms': self.interval_ms,
               'link_label': source, 'message_date_utc': datetime.now(timezone.utc).isoformat() if source == 'USB received' else None}
        self.packets.append((t, row))
        if self.viewer.follow.get() or self.viewer.index < 0:
            i = len(self.packets)-1
            self.viewer.set_packets('USB / HEX', self.packets, i, t,
                                    timeline_label='Nominal sequence timeline (not UTC)')
        else:
            self.viewer.render()

    def open_hex(self, text):
        try:
            packet, decoded = decode_hex(text)
            self.add(packet, decoded, 'Manual HEX')
            self.viewer.select(len(self.packets)-1)
        except ValueError as exc:
            self.viewer.status.configure(text=str(exc))

    def poll(self):
        if self.port is not None:
            try:
                self.buffer.extend(self.port.read(min(self.port.in_waiting, 65536)))
                while b'\n' in self.buffer:
                    line, _, remaining = self.buffer.partition(b'\n')
                    self.buffer = bytearray(remaining)
                    line = line.decode('ascii', errors='replace').strip()
                    result = handle_line(self.port, line)
                    if result is not None:
                        self.add(*result, 'USB received')
                    elif line and line not in ('RTC?', 'TIME?'):
                        self.viewer.status.configure(text=line)
                        print(line, flush=True)
                if len(self.buffer) > 65536:
                    self.buffer.clear()
            except OSError as exc:
                self.viewer.status.configure(text=f'Serial error: {exc}')
                self.port.close()
                self.port = None
        self.root.after(30, self.poll)


def main():
    p = argparse.ArgumentParser()
    p.add_argument('port', nargs='?', help='COM port; omit for offline HEX viewing')
    p.add_argument('--interval-ms', type=int, default=60000)
    a = p.parse_args()
    if not 0 < a.interval_ms <= 180000:
        p.error('invalid interval')
    port = None
    if a.port:
        import serial
        port = serial.Serial(a.port, 115200, timeout=0, write_timeout=1)
    root = tk.Tk()
    SerialApp(root, port, a.interval_ms)
    root.mainloop()


if __name__ == '__main__':
    main()
