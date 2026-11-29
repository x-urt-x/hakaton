"""Optional GUI for the same read-only diagnostics run in the console."""
import tkinter as tk
from tkinter import ttk
from threading import Thread
from queue import Queue, Empty
from types import SimpleNamespace
from matplotlib.figure import Figure
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg, NavigationToolbar2Tk
from common.observation_plot import draw_device
from .pipeline import run_pipeline
from .drift_plot import draw_drift
from .network_plot import draw_network
from .background_plot import draw_background
from .streams_plot import draw_streams
from .hypothesis_review import format_state, format_observation_frequency
from .hypothesis_checks import diagnostic_rows


def state_changes(before, after):
    """Describe actual state changes, including bounds and confidence."""
    def parameter_text(p):
        if p is None:
            return 'Unknown'
        return f'{p.value} {p.unit} [{p.minimum} .. {p.maximum}] (confidence={p.confidence})'
    old = {p.name: p for p in before.parameters}
    new = {p.name: p for p in after.parameters}
    changes = [f'{name}: {parameter_text(old.get(name))} -> {parameter_text(new.get(name))}'
               for name in dict.fromkeys((*old, *new)) if old.get(name) != new.get(name)]
    for key in ('status', 'confidence', 'start', 'end', 'region'):
        a, b = getattr(before, key), getattr(after, key)
        if a != b:
            if key == 'region':
                def region_text(region):
                    return 'Unknown' if region is None else f'{region.coordinate_system}: {len(region.cells)} cells'
                changes.append(f'Region: {region_text(a)} -> {region_text(b)}')
            else:
                changes.append(f'{key}: {a} -> {b}')
    return '\n'.join(changes) or 'No change'


def set_readonly_text(widget, value):
    widget.configure(state='normal')
    widget.delete('1.0', 'end')
    widget.insert('1.0', value)
    widget.configure(state='disabled')


def show(args,cfg,fixed,latest_window,session_window):
    root = tk.Tk()
    root.title(f'Pipeline diagnostics — {args.source} / {args.session_id}')
    root.geometry('1250x800')
    bar = ttk.Frame(root,padding=6)
    bar.pack(fill='x')
    ttk.Label(bar, text='Device:').pack(side='left', padx=(0, 4))
    selector = ttk.Combobox(bar, state='readonly', width=18)
    selector.pack(side='left', padx=(0, 12))
    ttk.Label(bar, text='Page:').pack(side='left', padx=(0, 4))
    page = ttk.Combobox(bar,state='readonly',width=17,values=('Observations','Movement','Network','Background','Streams','Hypotheses','Pulse data','Refinement'))
    page.set('Observations')
    page.pack(side='left',padx=6)
    ttk.Button(bar, text='Reload window', command=lambda: refresh(True)).pack(side='left', padx=8)
    status = ttk.Label(root, text='', padding=(6, 2))
    status.pack(fill='x')
    network_bar = ttk.Frame(root, padding=(6, 3))
    ttk.Label(network_bar, text='Snapshot (UTC):').pack(side='left', padx=(0, 4))
    snapshot = ttk.Combobox(network_bar, state='disabled', width=28)
    snapshot.pack(side='left', padx=(0, 12))
    ttk.Label(network_bar, text='Display radius (km):').pack(side='left', padx=(0, 4))
    radius = ttk.Combobox(network_bar, state='readonly', width=8,
                          values=('All', '2.5', '5', '7.5', '10', '15', '20', '50'))
    radius.set('All')
    radius.pack(side='left', padx=(0, 12))
    selected_only = tk.BooleanVar(root, value=False)
    ttk.Checkbutton(network_bar, text='Selected links only', variable=selected_only,
                    command=lambda: draw()).pack(side='left')
    background_bar = ttk.Frame(root, padding=(6, 3))
    show_original = tk.BooleanVar(root, value=True)
    show_common = tk.BooleanVar(root, value=True)
    show_difference = tk.BooleanVar(root, value=True)
    for text, variable in [('Original', show_original), ('Network median', show_common),
                           ('Difference', show_difference)]:
        ttk.Checkbutton(background_bar, text=text, variable=variable,
                        command=lambda: draw()).pack(side='left', padx=(0, 12))
    panes = ttk.Panedwindow(root,orient='vertical')
    panes.pack(fill='both',expand=True)
    charts = ttk.Frame(panes)
    panes.add(charts,weight=4)
    fig = Figure(figsize=(10,5),dpi=100)
    canvas = FigureCanvasTkAgg(fig,master=charts)
    canvas.get_tk_widget().pack(fill='both',expand=True)
    toolbar = NavigationToolbar2Tk(canvas,charts)
    review_panel = ttk.Frame(charts)
    review_bar = ttk.Frame(review_panel, padding=6)
    review_bar.pack(fill='x')
    ttk.Label(review_bar, text='Record:').pack(side='left')
    review_record = ttk.Combobox(review_bar, state='readonly', width=25)
    review_record.pack(side='left', padx=6)
    ttk.Label(review_bar, text='Revision:').pack(side='left')
    review_revision = ttk.Combobox(review_bar, state='readonly', width=40)
    review_revision.pack(side='left', padx=6)
    table_frame = ttk.Frame(review_panel)
    table_frame.pack(fill='x', padx=6, pady=(0, 6))
    columns = ('device', 'observation', 'level', 'timing', 'frequency', 'decision', 'reason')
    review_table = ttk.Treeview(table_frame, columns=columns, show='headings', height=7)
    for column, width in zip(columns, (75, 120, 115, 115, 115, 95, 250)):
        review_table.heading(column, text=column.title())
        review_table.column(column, width=width, minwidth=60, stretch=column == 'reason')
    table_scroll = ttk.Scrollbar(table_frame, orient='vertical', command=review_table.yview)
    review_table.configure(yscrollcommand=table_scroll.set)
    table_scroll.pack(side='right', fill='y')
    review_table.pack(fill='both', expand=True)
    review_text = tk.Text(review_panel, wrap='word')
    scroll = ttk.Scrollbar(review_panel, command=review_text.yview)
    review_text.configure(yscrollcommand=scroll.set)
    scroll.pack(side='right', fill='y')
    review_text.pack(fill='both', expand=True)
    review_text.configure(state='disabled')
    pulse_panel = ttk.Frame(charts)
    pulse_caption = ttk.Label(pulse_panel, text='Recorded measurements — not event compatibility')
    pulse_caption.pack(fill='x', padx=6, pady=6)
    pulse_frame = ttk.Frame(pulse_panel)
    pulse_frame.pack(fill='both', expand=True, padx=6)
    pulse_columns = ('observation', 'peak', 'level', 'frequency', 'low', 'mid', 'high', 'status', 'reason')
    pulse_table = ttk.Treeview(pulse_frame, columns=pulse_columns, show='headings')
    for key, heading, width in zip(pulse_columns,
            ('Observation', 'Peak UTC', 'Level (ADC RMS)', 'Frequency (Hz)', 'Low', 'Mid', 'High', 'Quality', 'Reason'),
            (110, 185, 120, 110, 60, 60, 60, 105, 300)):
        pulse_table.heading(key, text=heading)
        pulse_table.column(key, width=width, minwidth=50, stretch=key == 'reason')
    pulse_y = ttk.Scrollbar(pulse_frame, orient='vertical', command=pulse_table.yview)
    pulse_x = ttk.Scrollbar(pulse_frame, orient='horizontal', command=pulse_table.xview)
    pulse_table.configure(yscrollcommand=pulse_y.set, xscrollcommand=pulse_x.set)
    pulse_y.pack(side='right', fill='y')
    pulse_x.pack(side='bottom', fill='x')
    pulse_table.pack(fill='both', expand=True)
    pulse_detail = ttk.Label(pulse_panel, text='', wraplength=950, padding=6)
    pulse_detail.pack(fill='x')
    def select_pulse(event=None):
        selected = pulse_table.selection()
        values = pulse_table.item(selected[0], 'values') if selected else ()
        pulse_detail.configure(text=str(values[-1]) if values else '')
    pulse_table.bind('<<TreeviewSelect>>', select_pulse)
    def draw_pulses():
        pulse_table.delete(*pulse_table.get_children())
        pulse_detail.configure(text='')
        def fmt(value):
            return 'Unknown' if value is None else f'{value:.6g}'
        records = [m for m in result.pulse_measurements if m.device_id == selector.get()] if result else []
        pulse_caption.configure(text=f'{selector.get() or "No device"}: {len(records)} recorded impulses — measurement quality only')
        for m in records:
            shares = tuple(fmt(v) for v in m.spectrum) if m.spectrum else ('N/A',) * 3
            pulse_table.insert('', 'end', values=(f'{m.observation_id}:{m.part}',
                m.peak_utc.isoformat() if m.peak_utc is not None else 'Unknown',
                fmt(m.level), fmt(m.frequency), *shares, m.status, m.reason))
    refinement_panel = ttk.Frame(charts)
    refinement_bar = ttk.Frame(refinement_panel, padding=6)
    refinement_bar.pack(fill='x')
    ttk.Label(refinement_bar, text='Initial hypothesis:').pack(side='left')
    refinement_selector = ttk.Combobox(refinement_bar, state='readonly', width=48)
    refinement_selector.pack(side='left', padx=6)
    refinement_status = ttk.Label(refinement_panel, padding=6, wraplength=1100)
    refinement_status.pack(fill='x')
    refinement_split = ttk.Panedwindow(refinement_panel, orient='horizontal')
    refinement_split.pack(fill='both', expand=True, padx=6, pady=(0, 6))
    history_panel = ttk.Frame(refinement_split)
    final_panel = ttk.LabelFrame(refinement_split, text='Final hypothesis state', padding=5)
    refinement_split.add(history_panel, weight=3)
    refinement_split.add(final_panel, weight=1)
    history_frame = ttk.Frame(history_panel)
    history_frame.pack(fill='both', expand=True)
    history_columns = ('revision', 'device', 'observation', 'kind', 'raw_level', 'raw_time',
                       'raw_frequency', 'spectrum', 'level', 'timing', 'frequency',
                       'decision', 'change', 'reason')
    history_table = ttk.Treeview(history_frame, columns=history_columns, show='headings', height=8)
    for key, heading, width in zip(history_columns,
            ('Step', 'Device', 'Observation', 'Stage', 'ADC RMS', 'Peak UTC', 'Hz', 'Low / Mid / High',
             'Level check', 'Timing check', 'Frequency check', 'Decision', 'Applied changes', 'Reason'),
            (55, 75, 120, 150, 80, 190, 85, 145, 130, 130, 130, 95, 360, 340)):
        history_table.heading(key, text=heading)
        history_table.column(key, width=width, minwidth=45, stretch=False)
    history_y = ttk.Scrollbar(history_frame, orient='vertical', command=history_table.yview)
    history_x = ttk.Scrollbar(history_frame, orient='horizontal', command=history_table.xview)
    history_table.configure(yscrollcommand=history_y.set, xscrollcommand=history_x.set)
    history_y.pack(side='right', fill='y')
    history_x.pack(side='bottom', fill='x')
    history_table.pack(fill='both', expand=True)
    detail_frame = ttk.LabelFrame(history_panel, text='Selected revision', padding=4)
    detail_frame.pack(fill='both', expand=True, pady=(6, 0))
    refinement_detail = tk.Text(detail_frame, wrap='word', height=10, state='disabled')
    detail_scroll = ttk.Scrollbar(detail_frame, command=refinement_detail.yview)
    refinement_detail.configure(yscrollcommand=detail_scroll.set)
    detail_scroll.pack(side='right', fill='y')
    refinement_detail.pack(fill='both', expand=True)
    final_text = tk.Text(final_panel, wrap='word', width=32, state='disabled')
    final_scroll = ttk.Scrollbar(final_panel, command=final_text.yview)
    final_text.configure(yscrollcommand=final_scroll.set)
    final_scroll.pack(side='right', fill='y')
    final_text.pack(fill='both', expand=True)
    refinement_records = {}
    refinement_revisions = {}

    def select_refinement_row(event=None):
        selection = history_table.selection()
        r = refinement_revisions.get(selection[0]) if selection else None
        if r is None:
            set_readonly_text(refinement_detail, 'Select a recorded revision.')
            return
        actual = r.after if r.status == 'accepted' else r.before
        checks = '\n'.join(f'{c.name}: {c.status} | score={c.score} | {c.reason}' for c in r.checks)
        set_readonly_text(refinement_detail,
            f'Revision {r.revision}: {r.kind} / {r.status}\n{r.reason}\n\n'
            f'{checks or "No compatibility assessments recorded."}\n\n'
            f'APPLIED CHANGES\n{state_changes(r.before, actual)}\n\n'
            f'BEFORE\n{format_state(r.before)}\n\n'
            f'PROPOSED\n{format_state(r.after)}\n\n'
            f'AFTER DECISION\n{format_state(actual)}')

    def draw_refinement(event=None):
        refinement_records.clear()
        if result is not None:
            for h in result.hypotheses:
                if h.observation is not None and h.type == 'impulse':
                    refinement_records[f'{h.id} | {h.observation.device_id}'] = h
        prior = refinement_selector.get()
        labels = list(refinement_records)
        refinement_selector['values'] = labels
        refinement_selector.set(prior if prior in labels else (labels[0] if labels else ''))
        h = refinement_records.get(refinement_selector.get())
        history_table.delete(*history_table.get_children())
        refinement_revisions.clear()
        set_readonly_text(refinement_detail, '')
        if h is None:
            refinement_status.configure(text='No initial impulse hypotheses in this window.')
            set_readonly_text(final_text, '')
            return
        measurements = {(m.device_id, m.observation_id, m.part): m for m in result.pulse_measurements}
        visited = set()
        assessed = set()
        def fmt(value):
            return 'Unknown' if value is None else str(value)
        for r in h.history:
            ref = r.observation
            m = measurements.get((ref.device_id, ref.observation_id, ref.block_part)) if ref else None
            checks = {c.name: c for c in r.checks}
            if r.kind in ('review', 'device_coverage') and r.device_id is not None:
                visited.add(r.device_id)
                if any(c.status != 'unknown' for c in r.checks):
                    assessed.add(r.device_id)
            def check_text(name):
                c = checks.get(name)
                if c is None:
                    return 'Not assessed'
                return c.status if c.score is None else f'{c.score:.3f} ({c.status})'
            spectrum = (' / '.join(fmt(v) for v in m.spectrum) if m and m.spectrum else
                        'N/A' if m else 'Unknown')
            actual = r.after if r.status == 'accepted' else r.before
            iid = str(r.revision)
            refinement_revisions[iid] = r
            decision = ('Initial' if r.kind == 'registration' else
                        'Not assessed' if r.kind == 'device_coverage' else r.status)
            history_table.insert('', 'end', iid=iid, values=(
                r.revision, r.device_id or 'Unknown',
                f'{ref.observation_id}:{ref.block_part}' if ref else '—',
                r.kind, fmt(m.level if m else None), fmt(ref.observed_peak_utc if ref else None),
                fmt(ref.observed_dominant_frequency_hz if ref else None), spectrum,
                *(check_text(name) for name in ('Level', 'Timing', 'Frequency')),
                decision, state_changes(r.before, actual).replace('\n', '; '), r.reason))
        devices = {t.device_id for t in result.timelines} - {h.observation.device_id}
        unvisited = sorted(devices - visited)
        refinement_status.configure(text=(f'Seed: {h.observation.device_id} | '
            f'Devices visited: {len(devices & visited)}/{len(devices)} | '
            f'Compatibility assessed: {len(devices & assessed)}/{len(devices)} | '
            f'Unvisited: {", ".join(unvisited) or "None"}'))
        set_readonly_text(final_text, format_state(h.state))
        if refinement_revisions:
            last_id = next(reversed(refinement_revisions))
            history_table.selection_set(last_id)
            history_table.see(last_id)
            select_refinement_row()

    refinement_selector.bind('<<ComboboxSelected>>', draw_refinement)
    history_table.bind('<<TreeviewSelect>>', select_refinement_row)
    logs = tk.Text(panes,height=12,wrap='none')
    panes.add(logs,weight=1)
    logs.configure(state='disabled')
    queue = Queue()
    result = None
    busy = False
    last = None
    def append(text):
        logs.configure(state='normal')
        logs.insert('end',text+'\n')
        logs.see('end')
        logs.configure(state='disabled')
    def draw_review(event=None):
        records = result.hypotheses if result is not None else ()
        ids = [h.id for h in records]
        prior = review_record.get()
        review_record['values'] = ids
        review_record.set(prior if prior in ids else (ids[0] if ids else ''))
        h = next((h for h in records if h.id == review_record.get()), None)
        labels = ['Current'] + [f'{r.revision}: {r.kind} / {r.status}' for r in h.history] if h else []
        prior_revision = review_revision.get()
        review_revision['values'] = labels
        review_revision.set(prior_revision if prior_revision in labels else (labels[0] if labels else ''))
        if event is None or event.widget is not review_revision:
            review_table.delete(*review_table.get_children())
            if h is not None:
                for n, row in enumerate(diagnostic_rows(h, (t.device_id for t in result.timelines))):
                    revision, *values = row
                    review_table.insert('', 'end', iid=f'r{revision}' if revision is not None else f'd{n}', values=values)
        if h is None:
            content = 'No hypothesis records in this window.'
        else:
            content = f'{h.id} | {h.type}\n\n'
            if h.observation is not None:
                ref = h.observation
                content += (f'Device: {ref.device_id}\nObservation: {ref.observation_id}\n'
                            f'Block: {ref.block_part}\n'
                            f'Observed peak (UTC): {ref.observed_peak_utc or "Unknown"}\n'
                            f'{format_observation_frequency(ref)}\n\n')
            index = review_revision.current()
            if index <= 0:
                content += format_state(h.state)
            else:
                r = h.history[index-1]
                content += (f'Revision {r.revision}: {r.kind} / {r.status}\nReason: {r.reason}\n'
                            f'Observation references: {r.observation_ids}\n'
                            + (format_observation_frequency(r.observation) + '\n' if r.observation is not None else '')
                            + ''.join(f'{c.name}: {c.status} | score={c.score} | {c.reason}\n' for c in r.checks) + '\n'
                            f'BEFORE\n{format_state(r.before)}\n\nPROPOSED\n{format_state(r.after)}'
                            f'\n\nAFTER DECISION\n{format_state(r.after if r.status == 'accepted' else r.before)}')
        review_text.configure(state='normal')
        review_text.delete('1.0', 'end')
        review_text.insert('1.0', content)
        review_text.configure(state='disabled')
    def select_review_row(event=None):
        selection = review_table.selection()
        if selection and selection[0].startswith('r'):
            review_revision.current(int(selection[0][1:]))
            draw_review(SimpleNamespace(widget=review_revision))
    def draw(event=None):
        network_page = page.get() == 'Network'
        if network_page:
            if not network_bar.winfo_manager():
                network_bar.pack(fill='x', before=panes)
        else:
            network_bar.pack_forget()
        if page.get() == 'Background':
            if not background_bar.winfo_manager():
                background_bar.pack(fill='x', before=panes)
        else:
            background_bar.pack_forget()
        selected_panel = {'Pulse data': pulse_panel, 'Hypotheses': review_panel,
                          'Refinement': refinement_panel}.get(page.get())
        for panel in (pulse_panel, review_panel, refinement_panel):
            if panel is not selected_panel:
                panel.pack_forget()
        if selected_panel is not None:
            canvas.get_tk_widget().pack_forget()
            toolbar.pack_forget()
            selected_panel.pack(fill='both', expand=True)
            if selected_panel is pulse_panel:
                draw_pulses()
            elif selected_panel is review_panel:
                draw_review()
            else:
                draw_refinement()
            return
        if not toolbar.winfo_manager():
            toolbar.pack(side='bottom', fill='x')
        if not canvas.get_tk_widget().winfo_manager():
            canvas.get_tk_widget().pack(fill='both', expand=True)
        if result is None:
            return
        device = selector.get()
        timeline = next((t for t in result.timelines if t.device_id == device), None)
        fig.clear()
        snapshot.configure(state='readonly' if network_page and result.network.snapshots else 'disabled')
        if network_page:
            radius_m = None if radius.get() == 'All' else float(radius.get()) * 1000
            draw_network(fig, result.network, result.window, device, snapshot.current(),
                         radius_m=radius_m, selected_only=selected_only.get())
        elif page.get() == 'Background':
            draw_background(fig, result.background, result.window, device,
                            show_original.get(), show_common.get(), show_difference.get())
        elif page.get() == 'Streams':
            draw_streams(fig, result.streams, result.window, device)
        elif page.get() == 'Movement':
            draw_drift(fig, result.drift, result.window, device)
        elif timeline is None:
            fig.text(.5,.5,'No observations in this window',ha='center')
        else:
            w = result.window
            draw_device(fig,timeline.rows,w.start,0,(w.end-w.start).total_seconds())
            # Missing intervals are unknown, not zero amplitude.
            for ax in fig.axes:
                for a,b in timeline.gaps:
                    ax.axvspan((a-w.start).total_seconds(),(b-w.start).total_seconds(),color='gray',alpha=.15)
        fig.suptitle(f'{page.get()} — {device or "No device"}', fontsize=12, y=.98)
        if fig.axes:
            fig.subplots_adjust(top=min(fig.subplotpars.top, .88))
        toolbar.update()
        canvas.draw_idle()
    def refresh(force=False):
        nonlocal busy
        if busy:
            return
        w = latest_window(cfg) if args.mode == 'service' else fixed
        if not force and w is not None and last == w.end:
            return
        busy = True
        status.configure(text='Processing…')
        def work():
            try:
                queue.put((run_pipeline(args, w or session_window(args)), None))
            except Exception as exc:
                queue.put((None,str(exc)))
        Thread(target=work,daemon=True).start()
    def collect():
        nonlocal busy,result,last
        try:
            value,error=queue.get_nowait()
        except Empty:
            root.after(100,collect)
            return
        busy=False
        if error:
            append('ERROR '+error)
            print('ERROR '+error,flush=True)
            status.configure(text='Error; previous data retained')
        else:
            result=value
            last=result.window.end
            prior=selector.get()
            ids=[t.device_id for t in result.timelines]
            selector['values']=ids
            selector.set(prior if prior in ids else (ids[0] if ids else ''))
            previous_stamp = snapshot.get()
            times = [s.time.isoformat() for s in result.network.snapshots]
            snapshot['values'] = times
            snapshot.set(previous_stamp if previous_stamp in times else (times[-1] if times else ''))
            append('\n'.join(result.messages))
            status.configure(text=f'{len(ids)} devices | {last.isoformat()}')
            draw()
        root.after(100,collect)
    def tick():
        refresh()
        root.after(cfg['poll_seconds']*1000,tick)
    review_table.bind('<<TreeviewSelect>>', select_review_row)
    review_record.bind('<<ComboboxSelected>>', draw_review)
    review_revision.bind('<<ComboboxSelected>>', draw_review)
    selector.bind('<<ComboboxSelected>>',draw)
    page.bind('<<ComboboxSelected>>',draw)
    snapshot.bind('<<ComboboxSelected>>',draw)
    radius.bind('<<ComboboxSelected>>', draw)
    root.after(100,collect)
    if args.mode=='service':
        tick()
    else:
        refresh(True)
    root.mainloop()
