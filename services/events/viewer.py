"""Optional GUI for the same read-only diagnostics run in the console."""
import tkinter as tk
from tkinter import ttk
from threading import Thread
from queue import Queue, Empty
from matplotlib.figure import Figure
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg, NavigationToolbar2Tk
from common.observation_plot import draw_device
from .pipeline import run_pipeline
from .drift_plot import draw_drift
from .network_plot import draw_network
from .background_plot import draw_background
from .streams_plot import draw_streams
from .hypothesis_review import format_state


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
    page = ttk.Combobox(bar,state='readonly',width=17,values=('Observations','Movement','Network','Background','Streams','Hypotheses'))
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
    review_revision = ttk.Combobox(review_bar, state='readonly', width=20)
    review_revision.pack(side='left', padx=6)
    review_text = tk.Text(review_panel, wrap='word')
    scroll = ttk.Scrollbar(review_panel, command=review_text.yview)
    review_text.configure(yscrollcommand=scroll.set)
    scroll.pack(side='right', fill='y')
    review_text.pack(fill='both', expand=True)
    review_text.configure(state='disabled')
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
        records = tuple(h for h in result.hypotheses
                        if h.observation is None or h.observation.device_id == selector.get()) if result is not None else ()
        ids = [h.id for h in records]
        prior = review_record.get()
        review_record['values'] = ids
        review_record.set(prior if prior in ids else (ids[0] if ids else ''))
        h = next((h for h in records if h.id == review_record.get()), None)
        labels = ['Current'] + [f'{r.revision}: {r.status}' for r in h.history] if h else []
        prior_revision = review_revision.get()
        review_revision['values'] = labels
        review_revision.set(prior_revision if prior_revision in labels else (labels[0] if labels else ''))
        if h is None:
            content = 'No hypothesis records for the selected device.'
        else:
            content = f'{h.id} | {h.type}\n\n'
            if h.observation is not None:
                ref = h.observation
                content += (f'Device: {ref.device_id}\nObservation: {ref.observation_id}\n'
                            f'Block: {ref.block_part}\n'
                            f'Observed peak (UTC): {ref.observed_peak_utc or "Unknown"}\n\n')
            index = review_revision.current()
            if index <= 0:
                content += format_state(h.state)
            else:
                r = h.history[index-1]
                content += (f'Revision {r.revision}: {r.status}\nReason: {r.reason}\n'
                            f'Observation references: {r.observation_ids}\n\n'
                            f'BEFORE\n{format_state(r.before)}\n\nPROPOSED\n{format_state(r.after)}')
        review_text.configure(state='normal')
        review_text.delete('1.0', 'end')
        review_text.insert('1.0', content)
        review_text.configure(state='disabled')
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
        if page.get() == 'Hypotheses':
            canvas.get_tk_widget().pack_forget()
            toolbar.pack_forget()
            review_panel.pack(fill='both', expand=True)
            draw_review()
            return
        if review_panel.winfo_manager():
            review_panel.pack_forget()
            toolbar.pack(side='bottom', fill='x')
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
