import json
from datetime import datetime
from pathlib import Path
import ctypes as C
from .processors.acoustic import library
import tkinter as tk
from tkinter import ttk
import numpy as np
from matplotlib.figure import Figure
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg, NavigationToolbar2Tk
from matplotlib import colormaps
from .generators.acoustic import motor_terms
from common.packet_decoder import decode
from common.reconstruction import (time_step, envelope_centers, envelope_times, reconstruct,
                                   impulse_points, reconstruct_with_impulses)
from common.packet_viewer import PacketViewer


def read(path):
    with path.open(encoding='utf-8') as f:
        return [json.loads(line) for line in f]


def reference(raw, rows):
    # Native diagnostic replay keeps fixed-point RMS identical to firmware.
    fn=library().reference_blocks
    fn.restype=None
    fn.argtypes=[C.POINTER(C.c_uint16),C.c_uint32,C.POINTER(C.c_int32),C.POINTER(C.c_uint8),C.POINTER(C.c_uint32)]
    state=(C.c_int32*4)(); offset=0; tail=np.empty(0,dtype=np.uint8); previous=None; smooth_q8=None
    fast_x,fast_y,slow_x,slow_y,band_x,bands,freq=[],[],[],[],[],[],[]
    for t,r in rows:
        n=r['interval_ms']*8
        if offset+n>len(raw): break
        v=np.ascontiguousarray(raw[offset:offset+n],dtype=np.uint16)
        size=(n+127)//128
        levels=np.empty(size,dtype=np.uint8);energy=np.empty((size,3),dtype=np.uint32)
        fn(v.ctypes.data_as(C.POINTER(C.c_uint16)),n,state,levels.ctypes.data_as(C.POINTER(C.c_uint8)),energy.ctypes.data_as(C.POINTER(C.c_uint32)))
        fast_x.append(t+np.arange(size)*.016);fast_y.append(levels)
        f=[]
        for i in range(0,n,128*2048):
            chunk=np.asarray(v[i:i+128*2048],dtype=float);full=len(chunk)//128
            if full:
                x=chunk[:full*128].reshape(-1,128);x-=x.mean(axis=1,keepdims=True)
                sp=np.abs(np.fft.rfft(x,axis=1))**2;sp[:,0]=0
                f.append(np.argmax(sp,axis=1)*62.5)
            if len(chunk)%128:
                x=chunk[full*128:];x-=x.mean();sp=np.abs(np.fft.rfft(x,n=128))**2;sp[0]=0
                f.append(np.array([np.argmax(sp)*62.5]))
        freq.append(np.concatenate(f))
        centers=t+envelope_centers(n/8000)
        band_x.append(centers)
        levels_group=[]; band_group=[]
        joined=np.concatenate((tail,levels)); base=len(tail)
        counts=np.minimum(128,n-np.arange(size)*128)
        previous_ms=0
        for i in range(0,size,16):
            end=base+min(i+16,size)
            group=joined[max(0,end-16):end]
            median=int(np.median(group)+.5)
            now_ms=min((i+16)*16,n//8)
            dt=now_ms-previous_ms;previous_ms=now_ms
            # Match C++ Q8 arithmetic, including truncation toward zero.
            if smooth_q8 is None:
                smooth_q8=median*256
            else:
                numerator=(median*256-smooth_q8)*dt
                change=abs(numerator)//(2500+dt)
                smooth_q8+=change if numerator>=0 else -change
            levels_group.append((smooth_q8+128)//256)
            bs=(energy[i:i+16]/counts[i:i+16,None]).sum(axis=0);total=bs.sum()
            band_group.append(100*bs/total if total else [np.nan]*3)
        start=levels_group[0] if previous is None else previous
        slow_x.append(t+envelope_times(n/8000));slow_y.append(np.asarray([start]+levels_group))
        previous=levels_group[-1];tail=joined[-16:].copy()
        bands.append(np.asarray(band_group));offset+=n
    return tuple(np.concatenate(x,axis=0) if x else np.array([]) for x in (fast_x,fast_y,slow_x,slow_y,band_x,bands,freq))


def extrema_reduce(x,y,limit=12000):
    # Keep both extrema of each bin, including narrow peaks.
    if len(x)<=limit:return x,y
    width=int(np.ceil(len(x)/(limit//2)))
    full=len(x)//width; base=np.arange(full)*width
    q=y[:full*width].reshape(full,width)
    lo=base+np.argmin(q,axis=1);hi=base+np.argmax(q,axis=1)
    idx=np.unique(np.r_[lo,hi,np.arange(full*width,len(x)),0,len(x)-1])
    return x[idx],y[idx]


def emission(source,t):
    # Source-side envelope, without propagation or receiver gain.
    t=np.asarray(t,dtype=float)
    rel=t-source.get('start_s',0); end=source.get('end_s',float('inf'))
    active=(rel>=0)&(t<end)
    if source.get('kind','tone')=='pulse':
        period=source.get('period_s',0)
        phase=np.mod(rel,period) if period>0 else rel
        attack=max(source.get('attack_s',.004),1e-6)
        decay=max(source.get('decay_s',.025),1e-6)
        active &= (phase>=0)&(phase<source.get('pulse_duration_s',.08))
        env=np.minimum(np.maximum(phase,0)/attack,1)*np.exp(-np.maximum(phase-attack,0)/decay)
    else:
        env=np.ones_like(t);fade=source.get('fade_s',.2)
        if fade>0: env*=np.clip(rel/fade,0,1)*np.clip((end-t)/fade,0,1)
        mod=source.get('modulation_depth',0)
        if mod: env*=1+mod*np.sin(2*np.pi*source.get('modulation_hz',10)*t)
        if source.get('kind')=='motor': env*=motor_terms(source,t)[0]
    return active,env*active*source.get('amplitude_adc',0)


def activity_intervals(source,end):
    a=float(source.get('start_s',0));b=min(end,float(source.get('end_s',end)))
    if b<=max(0,a): return []
    if source.get('kind','tone')!='pulse': return [(max(0,a),b)]
    length=float(source.get('pulse_duration_s',.08));period=float(source.get('period_s',0))
    if period<=0: return [(max(0,a),min(b,a+length))] if a+length>0 else []
    first=max(0,int(np.floor((0-a-length)/period))+1)
    count=max(0,int(np.ceil((b-a)/period))-first)
    # A dense pulse train is rendered as a solid overview strip, but activity at the cursor remains exact.
    if count>5000 or length>=period: return [(max(0,a),b)]
    return [(max(0,x),min(b,x+length)) for x in a+np.arange(first,first+count)*period if x+length>0]


class Viewer:
    def __init__(self,root,output,device_id=None,config_path=None):
        self.root=root;self.output=Path(output);self.truth=read(self.output/'ground_truth.jsonl')
        rows=read(self.output/'observations.jsonl')
        if not rows or not self.truth: raise ValueError('No observations')
        for row in rows:
            if 'decoded' in row:row['cached_decoded']=row['decoded']
            row['decoded'] = decode(bytes.fromhex(row['payload_hex']))
        self.times=np.array([r['time_s'] for r in self.truth]); self.end=float(self.times[-1])
        self.origin=min(datetime.fromisoformat(r['observation_start_utc']) for r in rows)
        self.by_device={d:sorted((((datetime.fromisoformat(r['observation_start_utc'])-self.origin).total_seconds(),r) for r in rows if r['device_id']==d),key=lambda p:p[0]) for d in self.truth[0]['devices']}
        self.end=max(self.end,max((t+r['interval_ms']/1000 for data in self.by_device.values() for t,r in data),default=0))
        snapshot=self.output/'scenario.json'
        cfg_path=snapshot if snapshot.exists() else Path(config_path or 'config.json')
        self.cfg=json.loads(cfg_path.read_text(encoding='utf-8')) if cfg_path.exists() else {}
        self.snapshot=snapshot.exists();self.sources={s['id']:s for s in self.cfg.get('sources',[])}
        self.objects=[(k,d) for k in ('devices','sources') for d in self.truth[0][k]]
        self.xy={key:np.array([r[key[0]][key[1]] for r in self.truth]) for key in self.objects}
        self.colors={key:colormaps['tab10' if key[0]=='devices' else 'Dark2'](i% (10 if key[0]=='devices' else 8)) for i,key in enumerate(self.objects)}
        manifest_path=self.output/'raw_manifest.json';manifest=json.loads(manifest_path.read_text(encoding='utf-8')) if manifest_path.exists() else {}
        self.raw={d:np.memmap(self.output/m['file'],dtype=m.get('dtype','<u2'),mode='r') for d,m in manifest.items() if (self.output/m['file']).exists() and (self.output/m['file']).stat().st_size>0}
        self.cache={};self.pending_seek=None;self.detail_background=None;self.selected=None;self.t=0.;self.cursors=[];self.detail_visible=True;self.rows=rows
        root.title('Acoustic MVP | scenario viewer');root.geometry('1440x880');root.minsize(1000,620)
        outer=ttk.Frame(root,padding=8);outer.pack(fill='both',expand=True);outer.columnconfigure(0,weight=1);outer.rowconfigure(1,weight=1)
        stats=ttk.Frame(outer);stats.grid(row=0,column=0,sticky='ew',pady=(0,5))
        s=self.cfg.get('simulation',{});c=self.cfg.get('communication',{});a=self.cfg.get('acoustic',{})
        intervals=sorted({r['interval_ms']/1000 for r in rows}); lost=sum(bool(r.get('lost')) for r in rows)
        ttk.Label(stats,text=f"Duration: {self.end:g} s   |   Devices: {len(self.by_device)}   |   Sources: {len(self.truth[0]['sources'])}   |   Interval: {', '.join(map(str,intervals))} s   |   Packets: {len(rows)} ({lost} lost)",font=('TkDefaultFont',11,'bold')).pack(anchor='w')
        ttk.Label(stats,text=f"Seed: {s.get('seed','?')}   |   Noise RMS: {a.get('global_noise_rms_adc','?')} global / {a.get('local_noise_rms_adc','?')} local   |   Link delay: {c.get('delay_min_s','?')}–{c.get('delay_max_s','?')} s   |   Truth step: {s.get('truth_step_s','?')} s" + ('' if self.snapshot else '   |   Current config (not saved with run)'),wraplength=1250).pack(anchor='w')
        wind=self.cfg.get('wind',{})
        if wind.get('enabled'):
            ttk.Label(stats,text=f"Wind XYZ: {wind.get('velocity_m_s')} m/s   |   Common gust RMS: {wind.get('gust_rms_m_s')}   |   Local drift RMS: {wind.get('local_rms_m_s')}").pack(anchor='w')
        self.panes=ttk.Panedwindow(outer,orient='horizontal');self.panes.grid(row=1,column=0,sticky='nsew')
        left=ttk.Frame(self.panes);self.right=ttk.Frame(self.panes,padding=(7,0,0,0));self.panes.add(left,weight=3);self.panes.add(self.right,weight=2);left.columnconfigure(0,weight=1);left.rowconfigure(0,weight=1);self.right.columnconfigure(0,weight=1);self.right.rowconfigure(3,weight=1)
        self.mapfig=Figure(figsize=(7,6),dpi=100);self.mapfig.subplots_adjust(left=.18,right=.95,bottom=.09,top=.93,hspace=.48);gs=self.mapfig.add_gridspec(2,1,height_ratios=[5,1.1]);self.map=self.mapfig.add_subplot(gs[0]);self.activity=self.mapfig.add_subplot(gs[1]);
        self.mapcanvas=FigureCanvasTkAgg(self.mapfig,master=left);self.mapcanvas.get_tk_widget().grid(row=0,column=0,sticky='nsew')
        toolbar=NavigationToolbar2Tk(self.mapcanvas,left,pack_toolbar=False);toolbar.update();toolbar.grid(row=1,column=0,sticky='ew')
        choice=ttk.Frame(left);choice.grid(row=2,column=0,sticky='ew',pady=3)
        ttk.Label(choice,text='Objects (select to inspect)').pack(anchor='w')
        listrow=ttk.Frame(choice);listrow.pack(fill='x');self.listbox=tk.Listbox(listrow,height=min(6,max(2,len(self.objects))),exportselection=False);self.listbox.pack(side='left',fill='x',expand=True)
        scroll=ttk.Scrollbar(listrow,orient='vertical',command=self.listbox.yview);scroll.pack(side='left',fill='y');self.listbox.configure(yscrollcommand=scroll.set)
        self.listbox.bind('<<ListboxSelect>>',self.list_select)
        self.header=ttk.Label(self.right,text='Object detail',font=('TkDefaultFont',12,'bold'));self.header.grid(row=0,column=0,sticky='w')
        controls=ttk.Frame(self.right);controls.grid(row=1,column=0,sticky='ew');self.show_input=tk.BooleanVar(value=True);self.show_compressed=tk.BooleanVar(value=True)
        self.incheck=ttk.Checkbutton(controls,text='Input ADC metrics',variable=self.show_input,command=self.draw_detail);self.incheck.pack(side='left')
        self.compcheck=ttk.Checkbutton(controls,text='Compressed',variable=self.show_compressed,command=self.draw_detail);self.compcheck.pack(side='left')
        ttk.Button(controls,text='Hide detail',command=self.hide_detail).pack(side='right')
        self.inspect_button=ttk.Button(controls,text='Inspect packet',command=self.inspect_packet);self.inspect_button.pack(side='right',padx=4)
        self.inspector=None
        self.note=ttk.Label(self.right,text='',wraplength=490,justify='left');self.note.grid(row=2,column=0,sticky='ew')
        self.detailfig=Figure(figsize=(6,6),dpi=100,layout="constrained");self.detailcanvas=FigureCanvasTkAgg(self.detailfig,master=self.right);self.detailcanvas.get_tk_widget().grid(row=3,column=0,sticky='nsew')
        toolbar2=NavigationToolbar2Tk(self.detailcanvas,self.right,pack_toolbar=False);toolbar2.update();toolbar2.grid(row=4,column=0,sticky='ew')
        self.detailinfo=ttk.Label(self.right,text='',wraplength=490,justify='left');self.detailinfo.grid(row=5,column=0,sticky='ew')
        bottom=ttk.Frame(outer);bottom.grid(row=2,column=0,sticky='ew',pady=(6,0));ttk.Label(bottom,text='Time (s)').pack(side='left')
        self.timevar=tk.DoubleVar(value=0);self.slider=ttk.Scale(bottom,from_=0,to=self.end,variable=self.timevar,command=lambda v:self.schedule_seek(float(v)));self.slider.pack(side='left',fill='x',expand=True,padx=8)
        self.timeentry=tk.StringVar(value='0.000');entry=ttk.Entry(bottom,textvariable=self.timeentry,width=11);entry.pack(side='left');entry.bind('<Return>',self.go_time)
        ttk.Button(bottom,text='Go',command=self.go_time).pack(side='left',padx=3)
        self.clock=ttk.Label(bottom,text='');self.clock.pack(side='left',padx=8)
        self.status=ttk.Label(outer,text='Solid source = emitting now; faint = inactive. Source positions are simulation truth.',wraplength=1200);self.status.grid(row=3,column=0,sticky='w')
        self.marks={};self.paths={};self.labels={};self.init_map();self.mapcanvas.mpl_connect('pick_event',self.pick);self.mapcanvas.mpl_connect('button_press_event',self.timeline_click)
        self.detailcanvas.mpl_connect('draw_event',self.capture_detail);self.seek(0);initial=next((k for k in self.objects if k[1]==device_id),None) if device_id else next((k for k in self.objects if k[0]=='devices'),None)
        if initial:self.select(initial)

    def init_map(self):
        allxy=[]; source_keys=[k for k in self.objects if k[0]=='sources']
        for i,key in enumerate(self.objects):
            kind,name=key;xy=self.xy[key];allxy.append(xy[:,:2]);c=self.colors[key]
            self.map.plot(xy[:,0],xy[:,1],ls='-' if kind=='devices' else '--',color=c,alpha=.27,lw=1.5)
            self.paths[key],=self.map.plot([],[],ls='-' if kind=='devices' else '--',color=c,alpha=.9,lw=2)
            self.marks[key],=self.map.plot([],[],marker='o' if kind=='devices' else '^',ls='none',color=c,ms=9,picker=7)
            self.labels[key]=self.map.annotate(name,(0,0),xytext=(7,6),textcoords='offset points',fontsize=8,color=c)
            self.listbox.insert('end',('Device  ' if kind=='devices' else 'Source  ')+name)
            self.listbox.itemconfig(i,fg='#%02x%02x%02x'%tuple(int(x*255) for x in c[:3]))
        if allxy:
            xy=np.concatenate(allxy);lo=xy.min(axis=0);hi=xy.max(axis=0);span=max(float(max(hi-lo)),1.);mid=(lo+hi)/2;half=np.maximum((hi-lo)/2+span*.1,span*.3)
            self.map.set(xlim=(mid[0]-half[0],mid[0]+half[0]),ylim=(mid[1]-half[1],mid[1]+half[1]))
        self.map.set(xlabel='X (m)',ylabel='Y (m)');self.map.set_aspect('equal',adjustable='box');self.map.grid(alpha=.22)
        for j,key in enumerate(source_keys):
            src=self.sources.get(key[1]);c=self.colors[key]
            self.activity.hlines(j,0,self.end,color=c,alpha=.13,lw=6)
            if src:
                intervals=activity_intervals(src,self.end)
                if intervals:self.activity.hlines([j]*len(intervals),[a for a,b in intervals],[b for a,b in intervals],color=c,lw=5)
        self.activity.set(xlim=(0,self.end),yticks=list(range(len(source_keys))),yticklabels=[k[1] for k in source_keys],xlabel='Simulation time (s)',title='Source activity (emission time)');self.activity.set_ylim(-.6,max(.6,len(source_keys)-.4));self.activity.grid(axis='x',alpha=.2)
        self.activity_cursor=self.activity.axvline(0,color='black',lw=1)
        self.mapcanvas.draw_idle()

    def list_select(self,_):
        sel=self.listbox.curselection()
        if sel:self.select(self.objects[sel[0]])

    def pick(self,event):
        for key,mark in self.marks.items():
            if event.artist is mark:self.select(key);return

    def timeline_click(self,event):
        if event.inaxes is self.activity and event.xdata is not None and event.button==1 and not self.mapcanvas.toolbar.mode:
            self.seek(max(0,min(self.end,event.xdata)))

    def inspect_packet(self):
        if self.selected is None or self.selected[0]!='devices':return
        if self.inspector is None or not self.inspector.window.winfo_exists():
            self.inspector=PacketViewer(tk.Toplevel(self.root),on_refresh=self.refresh_inspector)
            self.refresh_inspector()
        else:
            self.refresh_inspector();self.inspector.window.deiconify();self.inspector.window.lift()

    def refresh_inspector(self):
        if self.selected is None or self.selected[0]!='devices':return
        name=self.selected[1];data=self.by_device[name]
        index=next((i for i,(t,r) in enumerate(data) if t<=self.t<t+r['interval_ms']/1000),-1)
        if index<0 and data and abs(self.t-(data[-1][0]+data[-1][1]['interval_ms']/1000))<1e-8:
            index=len(data)-1
        self.inspector.set_packets(name,data,index,self.t,self.cache.get(name),'Simulation timeline')

    def hide_detail(self):
        if self.detail_visible:self.panes.forget(self.right);self.detail_visible=False

    def select(self,key):
        if not self.detail_visible:self.panes.add(self.right,weight=2);self.detail_visible=True
        if self.selected==key:
            self.seek(self.t);return
        self.selected=key;idx=self.objects.index(key);self.listbox.selection_clear(0,'end');self.listbox.selection_set(idx);self.listbox.see(idx)
        self.draw_detail();self.seek(self.t)

    def go_time(self,_=None):
        try:t=min(self.end,max(0.,float(self.timeentry.get().replace(',','.'))))
        except ValueError:return
        self.timevar.set(t);self.seek(t)

    def schedule_seek(self,t):
        self.requested_time=t
        if self.pending_seek is None:
            self.pending_seek=self.root.after(40,self.flush_seek)

    def flush_seek(self):
        self.pending_seek=None;self.seek(self.requested_time)

    def capture_detail(self,event):
        self.detail_background=self.detailcanvas.copy_from_bbox(self.detailfig.bbox)
        self.draw_cursors()

    def draw_cursors(self):
        if not self.detail_visible or self.detail_background is None:return
        self.detailcanvas.restore_region(self.detail_background)
        for line in self.cursors:line.axes.draw_artist(line)
        self.detailcanvas.blit(self.detailfig.bbox)

    def seek(self,t):
        self.t=float(t)
        if abs(self.timevar.get()-self.t)>1e-8:self.timevar.set(self.t)
        self.timeentry.set(f'{self.t:.3f}');self.clock.configure(text=f'{self.t:.3f} / {self.end:g} s')
        active_names=[]
        for key in self.objects:
            xy=self.xy[key];p=np.array([np.interp(t,self.times,xy[:,k]) for k in range(3)]);i=np.searchsorted(self.times,t,side='right')
            self.paths[key].set_data(np.r_[xy[:i,0],p[0]],np.r_[xy[:i,1],p[1]])
            self.marks[key].set_data([p[0]],[p[1]]);self.labels[key].xy=p[:2]
            src=self.sources.get(key[1]) if key[0]=='sources' else None
            active=bool(emission(src,t)[0]) if src is not None else key[0]=='devices'
            if key[0]=='sources' and active:active_names.append(key[1])
            alpha=1 if active else .25;self.marks[key].set_alpha(alpha);self.labels[key].set_alpha(max(alpha,.65) if key!=self.selected else 1)
            self.marks[key].set_markersize(13 if key==self.selected else 9);self.marks[key].set_markeredgecolor('black' if key==self.selected else self.colors[key]);self.marks[key].set_markeredgewidth(1.4 if key==self.selected else .7)
        self.map.set_title(f'Positions at {t:.3f} s | active sources: {len(active_names)}');self.activity_cursor.set_xdata([t,t]);self.mapcanvas.draw_idle()
        for line in self.cursors:line.set_xdata([t,t])
        self.update_detail_info();self.draw_cursors()

    def plot_reduced(self, ax, x, y, limit=12000, **kwargs):
        x,y=np.asarray(x),np.asarray(y)
        rx,ry=extrema_reduce(x,y,limit)
        line,=ax.plot(rx,ry,**kwargs)
        self.detail_series.append((line,x,y,limit))
        return line

    def refresh_detail_range(self, ax):
        lo,hi=sorted(ax.get_xlim())
        for line,x,y,limit in self.detail_series:
            a=max(0,np.searchsorted(x,lo)-1);b=min(len(x),np.searchsorted(x,hi,side='right')+1)
            rx,ry=extrema_reduce(x[a:b],y[a:b],limit)
            line.set_data(rx,ry)

    def draw_detail(self):
        if self.selected is None:return
        kind,name=self.selected;self.inspect_button.state(['!disabled'] if kind=='devices' else ['disabled']);self.header.configure(text=('Device: ' if kind=='devices' else 'Source: ')+name)
        self.detail_background=None;self.detail_series=[];self.detailfig.clear();axes=self.detailfig.subplots(3,1,sharex=True);self.cursors=[]
        if kind=='devices':
            self.incheck.state(['!disabled'] if name in self.raw else ['disabled']);self.compcheck.state(['!disabled'])
            data=self.by_device[name]; ac=[(t,r) for t,r in data if 'slow_envelope' in r['decoded']]
            self.note.configure(text='Input: native RMS / smoothed median (2.5 s); FFT reference. Compressed: shared boundary levels; stems are absolute impulse levels; triangles = estimated periodic peaks.')
            a,b,c=axes;colors=['#3466ad','#bb742e','#329467'];names=['Low','Mid','High']
            if self.show_input.get() and name in self.raw and ac:
                if name not in self.cache:
                    self.status.configure(text=f'Reading input metrics for {name}...');self.root.update_idletasks();self.cache[name]=reference(self.raw[name],ac)
                fx,fy,sx,sy,bx,bs,freq=self.cache[name]
                self.plot_reduced(a,fx,fy,color='0.6',alpha=.65,lw=.6,label='Input RMS');a.plot(sx,sy,color='#3466ad',ls='--',lw=1.2,label='Input slow (2.5 s)')
                if len(bs):
                    for i,col in enumerate(colors):b.plot(bx,bs[:,i],color=col,alpha=.45,lw=.8,ls='--',label=names[i]+' input')
                if len(fx)==len(freq):
                    mask=(fy>=8)&(freq>0);self.plot_reduced(c,fx[mask],freq[mask],limit=8000,marker='.',ls='none',color='0.55',ms=2,alpha=.4,label='Input FFT (RMS code ≥ 8)')
            if self.show_compressed.get():
                # Consecutive packets from uninterrupted sampling share the boundary level.
                # A lost packet is still available in simulation diagnostics, shown dotted.
                segments={k:[] for k in ((False,False),(False,True),(True,False),(True,True))};peaks={k:[] for k in segments};freqs={k:[] for k in segments}
                for i,(t,r) in enumerate(ac):
                    dec=r['decoded'];n=r['interval_ms']/1000;step=time_step(r['interval_ms']);x,y=reconstruct(dec['slow_envelope'],n,step);lost=bool(r.get('lost'));ls=':' if lost else '-'
                    bx,by=x,y
                    a.plot(t+x,y,color='#198675',lw=2,ls=ls,marker='o',ms=2,label='Slow envelope' if i==0 else None)
                    tx,ty=reconstruct_with_impulses(dec['slow_envelope'],dec['impulse_block'],n,step,(bx,by))
                    a.plot(t+tx,ty,color='#c05a20',lw=1.2,ls=ls,label='Envelope + reconstructed peaks' if i==0 else None)
                    for j,k in enumerate(('low_share','mid_share','high_share')):b.plot([t,t+n],[dec['slow_envelope'][k]*100/63]*2,color=colors[j],lw=2,ls=ls,label=names[j]+' packet' if i==0 else None)
                    # A separate impulse trace remains visible even if the estimated slow level is higher.
                    for tx,py,estimated,f in impulse_points(dec['impulse_block'],n,step):
                        if not 0<=tx<n:continue
                        segments[estimated,lost].append([(t+tx,0),(t+tx,py)])
                        peaks[estimated,lost].append((t+tx,py))
                        if f:freqs[estimated,lost].append((t+tx,f))
                from matplotlib.collections import LineCollection
                for estimated,lost in segments:
                    key=(estimated,lost);alpha=.3 if lost else .65
                    if segments[key]:
                        a.add_collection(LineCollection(segments[key],colors='#a65321',linewidths=.8,alpha=alpha,linestyles='dotted' if estimated or lost else 'solid'))
                        px,py=np.array(peaks[key]).T;a.scatter(px,py,marker='^' if estimated else 'x',color='#a65321',s=13,alpha=alpha,label=('Periodic peaks (estimated)' if estimated else 'Impulse peaks')+(' (lost)' if lost else ''),zorder=4)
                    if freqs[key]:
                        px,py=np.array(freqs[key]).T;c.scatter(px,py,marker='^' if estimated else 'x',color='#a65321',s=13,alpha=alpha,label=('Periodic frequency' if estimated else 'Impulse frequency')+(' (lost)' if lost else ''))
            for t,r in ac[1:]:a.axvline(t,color='0.5',alpha=.15,lw=.65,ls='--')
            a.set(ylabel='Level code');b.set(ylabel='Band share (%)',ylim=(-3,103));c.set(ylabel='Frequency (Hz)',ylim=(0,4200));
            if name not in self.raw:self.note.configure(text='No saved input ADC. Regenerate with --save-raw. Compressed data only.')
            if not ac:self.note.configure(text='No acoustic metrics for this sensor type.')
            a.set_ylim(bottom=0)
        else:
            self.incheck.state(['disabled']);self.compcheck.state(['disabled']);a,b,c=axes;src=self.sources.get(name);xy=self.xy[self.selected]
            self.note.configure(text='Source ground truth: configured emission and trajectory. No independent per-source compressed signal or server detection is available.')
            if src:
                # Include pulse boundaries and peaks so even a short isolated pulse is visible.
                ts=np.linspace(0,self.end,min(250000,max(2,int(self.end*1000)+1)))
                if src.get('kind')=='pulse':
                    ints=activity_intervals(src,self.end);extra=[v for lo,hi in ints for v in (lo,min(hi,lo+src.get('attack_s',.004)),max(lo,hi-1e-7),hi)]
                    ts=np.unique(np.r_[ts,extra]);
                active,env=emission(src,ts);self.plot_reduced(a,ts,env,color=self.colors[self.selected],lw=1.2,label='Configured emission envelope')
                for tone in src.get('tones',[]):
                    f=tone['frequency_hz']; intervals=activity_intervals(src,self.end)
                    if src.get('kind')=='motor':
                        _,_,ratio=motor_terms(src,ts)
                        self.plot_reduced(c,ts[active],f*ratio[active],lw=.8,label=f'{f:g} Hz (modulated)')
                    elif intervals:c.hlines([f]*len(intervals),[lo for lo,hi in intervals],[hi for lo,hi in intervals],lw=1.2,label=f'{f:g} Hz (configured)')
            else:self.note.configure(text='Source configuration unavailable; trajectory only.')
            for i,k in enumerate(('X','Y','Z')):b.plot(self.times,xy[:,i],label=k)
            a.set(ylabel='Amplitude (ADC ref.)',ylim=(0,max(1,a.get_ylim()[1])));b.set(ylabel='Position (m)');c.set(ylabel='Source tone (Hz)',ylim=(0,max(4000,c.get_ylim()[1])))
        for ax in axes:
            ax.set_xlim(0,self.end);ax.grid(alpha=.2);self.cursors.append(ax.axvline(self.t,color='black',lw=1,alpha=.7,animated=True));handles,labels=ax.get_legend_handles_labels()
            if handles:
                if kind=='devices':
                    ax.legend(loc='center left',bbox_to_anchor=(1.02,.5),fontsize=7,frameon=False,borderaxespad=0)
                else:
                    ax.legend(loc='upper right',fontsize=7,ncol=2 if len(handles)>3 else 1)
        for ax in axes:ax.callbacks.connect('xlim_changed',self.refresh_detail_range)
        axes[-1].set_xlabel('Simulation time (s)');self.detailcanvas.draw_idle();self.status.configure(text='Select a marker or object in the list. Use the bottom timeline to move all cursors.');self.update_detail_info()

    def update_detail_info(self):
        if self.selected is None:return
        kind,name=self.selected;xy=self.xy[self.selected];p=[np.interp(self.t,self.times,xy[:,k]) for k in range(3)];text=f'Position: ({p[0]:.2f}, {p[1]:.2f}, {p[2]:.2f}) m'
        if kind=='devices':
            data=self.by_device[name];r=next((r for t,r in data if t<=self.t<t+r['interval_ms']/1000),None)
            if r is None and data and self.t==self.end:r=data[-1][1]
            if r and 'slow_envelope' in r['decoded']:
                d=r['decoded'];s=d['slow_envelope'];imp=d['impulse_block'];step=time_step(r['interval_ms']);w=lambda n:'n/a' if n==4095 else f'{n*step:.3f}s'
                text+=f"\nPacket: {'lost' if r.get('lost') else 'received'} | {imp['type']} | clipping: {d['clipping']}\nStart / peak / end: {s['start_level']} / {s['peak_level']} / {s['end_level']} | widths: {w(s['width_left'])}, {w(s['width_right'])}"
                if imp['type']=='periodic':text+=f"\nPeriodic: {imp['impulse_count']} peaks | period {imp['mean_period']*.016:.3f}s | mean level {imp['mean_peak_level']}"
        else:
            src=self.sources.get(name)
            if src:
                active,env=emission(src,self.t);text+=f"\n{'ACTIVE' if active else 'Inactive'} | {src.get('kind','tone')} | amplitude: {float(env):.2f} ADC ref."
        self.detailinfo.configure(text=text+'\n'*(2-text.count('\n')))


def view(output,device_id=None,config_path=None):
    root=tk.Tk();viewer=Viewer(root,output,device_id,config_path);root.mainloop()
