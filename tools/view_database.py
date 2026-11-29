"""Read-only inspection of stored acoustic observations."""
import argparse
from datetime import datetime, timezone
import tkinter as tk
from queue import Queue, Empty
from threading import Thread
from tkinter import ttk

from matplotlib.figure import Figure
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg, NavigationToolbar2Tk

from common.database import DEFAULT_CONFIG
from common.observation_reader import utc_arg, load_rows, group_rows
from common.observation_plot import fmt, draw_device


class Viewer:
    def __init__(self, root, args):
        self.root, self.args = root, args
        root.title(f'PostgreSQL observation viewer — {args.source} / {args.session_id}')
        root.geometry('1250x800')
        root.minsize(850, 500)
        bar = ttk.Frame(root, padding=6)
        bar.pack(fill='x')
        ttk.Label(bar, text='Device:').pack(side='left')
        self.device = ttk.Combobox(bar, state='readonly', width=18)
        self.device.pack(side='left', padx=4)
        self.device.bind('<<ComboboxSelected>>', self.select)
        ttk.Button(bar, text='Reload database', command=self.reload).pack(side='left', padx=5)
        self.auto = tk.BooleanVar(value=args.poll_seconds > 0)
        self.follow = tk.BooleanVar(value=True)
        auto_box = ttk.Checkbutton(bar, text='Auto refresh', variable=self.auto, command=self.toggle_auto)
        auto_box.pack(side='left')
        if args.poll_seconds == 0:
            auto_box.state(['disabled'])
        ttk.Checkbutton(bar, text='Full time range', variable=self.follow, command=self.select).pack(side='left')
        self.status = ttk.Label(bar, text='')
        self.status.pack(side='left', padx=8)
        panel = ttk.Panedwindow(root, orient='vertical')
        panel.pack(fill='both', expand=True)
        top = ttk.Frame(panel)
        panel.add(top, weight=3)
        self.fig = Figure(figsize=(10,5), dpi=100)
        self.canvas = FigureCanvasTkAgg(self.fig, master=top)
        self.canvas.get_tk_widget().pack(fill='both', expand=True)
        self.toolbar = NavigationToolbar2Tk(self.canvas, top)
        bottom = ttk.Frame(panel)
        panel.add(bottom, weight=1)
        columns = ('id','start','end','receipt','level','pulse','clipping')
        self.table = ttk.Treeview(bottom, columns=columns, show='headings', height=7)
        for key, title, width in zip(columns, ('ID','Observation start UTC','Observation end UTC',
                'Receipt UTC','Peak RMS','Pulse type','Clipping'), (55,220,220,220,80,90,75)):
            self.table.heading(key, text=title)
            self.table.column(key, width=width, minwidth=40)
        scroll = ttk.Scrollbar(bottom, orient='vertical', command=self.table.yview)
        horizontal = ttk.Scrollbar(bottom, orient='horizontal', command=self.table.xview)
        self.table.configure(yscrollcommand=scroll.set, xscrollcommand=horizontal.set)
        bottom.rowconfigure(0, weight=1)
        bottom.columnconfigure(0, weight=1)
        self.table.grid(row=0, column=0, sticky='nsew')
        scroll.grid(row=0, column=1, sticky='ns')
        horizontal.grid(row=1, column=0, sticky='ew')
        self.groups = {}
        self.rows = None
        self.origin = None
        self.window_end = None
        self.results = Queue()
        self.busy = False
        self.timer = None
        self.last_checked = ''
        self.last_error = None
        self.root.protocol('WM_DELETE_WINDOW', self.close)
        self.root.after(100, self.collect)
        self.reload()

    def close(self):
        if self.timer is not None:
            self.root.after_cancel(self.timer)
        self.root.destroy()

    def schedule(self):
        if self.timer is not None:
            self.root.after_cancel(self.timer)
            self.timer = None
        if self.auto.get() and self.args.poll_seconds > 0:
            self.timer = self.root.after(max(1, round(1000*self.args.poll_seconds)), self.reload)

    def toggle_auto(self):
        if self.auto.get() and self.args.poll_seconds > 0:
            self.reload()
        else:
            self.schedule()

    def reload(self):
        if self.timer is not None:
            self.root.after_cancel(self.timer)
            self.timer = None
        if self.busy:
            return
        self.busy = True
        self.status.configure(text='Querying database...')
        # Never access Tk widgets from the database worker.
        def worker():
            try:
                self.results.put((load_rows(self.args), None))
            except Exception as exc:
                self.results.put((None, str(exc)))
        Thread(target=worker, daemon=True).start()

    def collect(self):
        try:
            rows, error = self.results.get_nowait()
        except Empty:
            self.root.after(100, self.collect)
            return
        self.busy = False
        self.last_checked = datetime.now(timezone.utc).strftime('%H:%M:%S UTC')
        self.last_error = error
        if error is not None:
            self.status.configure(text='DB error; showing last data: ' + error.splitlines()[0])
        elif rows != self.rows:
            self.apply_rows(rows)
        else:
            self.update_status()
        self.schedule()
        self.root.after(100, self.collect)

    def apply_rows(self, rows):
        previous_origin = self.origin
        previous_xlim = self.fig.axes[0].get_xlim() if self.fig.axes else None
        previous = self.device.get()
        self.rows = rows
        self.groups = group_rows(rows)
        starts = [r['observation_start_utc'] for r in rows if r['observation_start_utc'] is not None]
        ends = [r['observation_end_utc'] for r in rows if r['observation_end_utc'] is not None]
        self.origin = self.args.start or (min(starts) if starts else None)
        self.window_end = self.args.end or (max(ends) if ends else None)
        self.device['values'] = tuple(self.groups)
        self.device.set(previous if previous in self.groups else next(iter(self.groups), ''))
        preserve = None
        if (not self.follow.get() and previous == self.device.get() and previous_xlim
                and previous_origin is not None and self.origin is not None):
            shift = (previous_origin-self.origin).total_seconds()
            preserve = tuple(v+shift for v in previous_xlim)
        self.select(preserve=preserve)

    def update_status(self):
        n = len(self.groups.get(self.device.get(), []))
        text = f'{n} selected / {len(self.rows or [])} total | {len(self.groups)} devices'
        if self.last_error:
            text += ' | DB error: ' + self.last_error.splitlines()[0]
        elif self.last_checked:
            text += ' | checked ' + self.last_checked
        self.status.configure(text=text)

    def select(self, event=None, preserve=None):
        rows = self.groups.get(self.device.get(), [])
        selection = self.table.selection()
        yview = self.table.yview()
        self.table.delete(*self.table.get_children())
        for row in rows:
            self.table.insert('', 'end', iid=str(row['id']), values=(row['id'], fmt(row['observation_start_utc']),
                fmt(row['observation_end_utc']), fmt(row['message_date_utc']),
                row['slow_peak_level'], row['pulse_type'], row['clipping']))
        for item in selection:
            if self.table.exists(item):
                self.table.selection_add(item)
        if yview:
            self.table.yview_moveto(yview[0])
        starts = [r['observation_start_utc'] for r in rows if r['observation_start_utc'] is not None]
        ends = [r['observation_end_utc'] for r in rows if r['observation_end_utc'] is not None]
        if not starts or not ends:
            self.fig.clear()
            self.fig.text(.5,.5,'No observations with resolved UTC timestamps', ha='center')
        else:
            origin = self.origin
            hi = (self.window_end-origin).total_seconds()
            draw_device(self.fig, rows, origin, 0, hi)
            if preserve is not None:
                self.fig.axes[0].set_xlim(*preserve)
        self.toolbar.update()
        self.update_status()
        self.canvas.draw_idle()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', required=True, help='Input source, e.g. simulation, serial, kineis, legacy')
    parser.add_argument('--session-id', required=True, type=int, help='Session ID (bigint)')
    parser.add_argument('--start', type=utc_arg, help='Window start, ISO 8601; naive timestamps are UTC')
    parser.add_argument('--end', type=utc_arg, help='Window end, ISO 8601; naive timestamps are UTC')
    parser.add_argument('--device', help='Optional device ID filter')
    parser.add_argument('--config', default=DEFAULT_CONFIG, help='Database .env path')
    parser.add_argument('--poll-seconds', type=float, default=2.0, help='Refresh interval in seconds; 0 disables auto refresh (default: 2)')
    args = parser.parse_args()
    if not args.source.strip() or args.source != args.source.strip():
        parser.error('--source must be nonempty without surrounding whitespace')
    if not -(2**63) <= args.session_id < 2**63:
        parser.error('--session-id outside bigint range')
    import math
    if not math.isfinite(args.poll_seconds) or args.poll_seconds < 0:
        parser.error('--poll-seconds must be finite and nonnegative')
    if args.start is not None and args.end is not None and args.start >= args.end:
        parser.error('--start must precede --end')
    root = tk.Tk()
    Viewer(root, args)
    root.mainloop()


if __name__ == '__main__':
    main()
