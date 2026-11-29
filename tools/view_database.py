"""Read-only inspection of stored acoustic observations."""
import argparse
from collections import defaultdict
from datetime import datetime, timezone
import tkinter as tk
from queue import Queue, Empty
from threading import Thread
from datetime import timedelta
from tkinter import ttk

from matplotlib.figure import Figure
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg, NavigationToolbar2Tk

from common.database import connect, DEFAULT_CONFIG
from common.reconstruction import reconstruct_stored_envelope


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
                    a.slow_start_level, a.slow_end_level, a.slow_peak_level,
                    a.slow_peak_utc, a.slow_left_utc, a.slow_right_utc,
                    a.slow_low_share, a.slow_mid_share, a.slow_high_share,
                    a.pulse_type, a.clipping,
                    ps.peak_utc AS single_peak_utc, ps.peak_level AS single_peak_level,
                    pd.peak_1_utc AS dual_peak_1_utc, pd.peak_level_1 AS dual_peak_level_1,
                    pd.peak_2_utc AS dual_peak_2_utc, pd.peak_level_2 AS dual_peak_level_2,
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


def group_rows(rows):
    groups = defaultdict(list)
    for row in rows:
        groups[row['device_id']].append(row)
    return dict(sorted(groups.items()))


def fmt(value):
    return value.astimezone(timezone.utc).isoformat(timespec='milliseconds') if value is not None else 'Unknown'


def draw_device(fig, rows, origin, lo, hi):
    """Plot each received observation separately; do not interpolate missing data."""
    fig.clear()
    axes = fig.subplots(3, 1, sharex=True)
    a, b, c = axes
    fig.subplots_adjust(left=.11, right=.78, top=.96, bottom=.10, hspace=.20)
    shown = set()
    def label(name):
        if name in shown:
            return None
        shown.add(name)
        return name
    skipped = 0
    for row in rows:
        start, end = row['observation_start_utc'], row['observation_end_utc']
        if start is None or end is None:
            skipped += 1
            continue
        t = (start-origin).total_seconds()
        stop = (end-origin).total_seconds()
        # Database fields are already in ADC RMS units and absolute UTC.
        x, y = reconstruct_stored_envelope(row)
        if len(x):
            a.plot(t+x, y, color='#3466ad', label=label('Reconstructed RMS'))
        else:
            skipped += 1
        kind = row['pulse_type']
        if kind == 'single':
            points = [(row['single_peak_utc'], row['single_peak_level'])]
        elif kind == 'dual':
            points = [(row[f'dual_peak_{i}_utc'], row[f'dual_peak_level_{i}']) for i in (1, 2)]
        elif kind == 'periodic':
            first = row['first_peak_utc']
            period = row['mean_period_ms']
            count = row['impulse_count'] or 0
            points = [(first + timedelta(milliseconds=i * (period or 0)), row['mean_peak_level'])
                      for i in range(count if period else min(1, count))] if first is not None else []
        else:
            points = []
        for timestamp, level in points:
            if timestamp is not None and level is not None and start <= timestamp <= end:
                periodic = kind == 'periodic'
                a.scatter((timestamp-origin).total_seconds(), level, s=22,
                          marker='x' if periodic else 'v', color='#ad4a3d', zorder=4,
                          label=label('Periodic (estimated)' if periodic else 'Stored peak'))
        for key, name, color in [('slow_low_share','Low','#3466ad'),
                                 ('slow_mid_share','Mid','#bb742e'),
                                 ('slow_high_share','High','#329467')]:
            if row[key] is not None:
                b.plot([t, stop], [100*row[key]]*2, color=color, label=label(name))
        delay = (row['message_date_utc']-end).total_seconds()
        c.scatter(stop, delay, color='#3466ad', s=12, label=label('Delivery delay'))
    a.set_ylabel('ADC RMS')
    a.set_ylim(bottom=0)
    b.set(ylabel='Band share (%)', ylim=(-3,103))
    c.set_ylabel('Delay (s)')
    c.set_xlabel('Seconds from ' + fmt(origin))
    for ax in axes:
        ax.grid(alpha=.22)
        if ax.get_legend_handles_labels()[0]:
            ax.legend(loc='center left', bbox_to_anchor=(1.02,.5), frameon=False, fontsize=8)
    a.set_xlim(lo, hi if hi > lo else lo+1)
    return skipped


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
