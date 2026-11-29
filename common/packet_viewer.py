"""One packet inspection window for simulation, USB and offline HEX."""
import tkinter as tk
from tkinter import ttk
import numpy as np
from matplotlib.figure import Figure
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg, NavigationToolbar2Tk
from .packet_decoder import decode
from .reconstruction import (time_step, reconstruct, impulse_shapes, impulse_points,
                             reconstruct_with_impulses)

def packet_report(name, data, index, selected_time, timeline_label="Simulation timeline"):
    """Decode the actual payload and report the exact knots used by the viewer."""
    t,r=data[index]; n=r['interval_ms']/1000; step=time_step(r['interval_ms'])
    payload=bytes.fromhex(r['payload_hex']); d=decode(payload)
    lines=[f'Device: {name}', f'{timeline_label}; selected time: {selected_time:.3f} s',
           f'Observation {index+1}/{len(data)}: [{t:.3f}, {t+n:.3f}) s',
           f'Observation UTC: {r.get("observation_start_utc", "?")}',
           f'Receipt UTC: {r.get("message_date_utc", "?")}',
           f'Link: {r.get("link_label", "LOST (simulation record)" if r.get("lost") else "RECEIVED")}',
           f'Payload ({len(payload)} bytes, MSB first): {payload.hex(" ").upper()}',
           'Bits: '+ ' '.join(f'{v:08b}' for v in payload),
           f'Cached decoded fields match payload: {d == r["cached_decoded"] if "cached_decoded" in r else "not supplied"}',
           f'Offset step: {step*1000:g} ms', '', 'HEADER',
           f'  start_time_ms = {d["start_time_ms"]} ms from UTC hour',
           f'  sensor_type = {d["sensor_type"]}']
    if 'slow_envelope' not in d:
        return '\n'.join(lines),d,None
    s=d['slow_envelope'];imp=d['impulse_block'];x,y=reconstruct(s,n,step)
    lines.extend([f'  clipping = {d["clipping"]}', '', 'SLOW ENVELOPE (raw code -> interpreted value)'])
    def fmt(key,val,impulse=False):
        if key in ('width_left','width_right'):
            return 'undefined (no crossing found)' if val==4095 else f'{val*step:.3f} s'
        if 'offset' in key: return f'{val*step:.3f} s relative / {t+val*step:.3f} s absolute'
        if 'share' in key: return f'{val*100/63:.2f} %'
        if 'frequency' in key: return f'{val*62.5:g} Hz' if val else 'undefined'
        if key in ('duration_1','duration_2'):
            return f'<= {16*2**val} ms' if val<7 else '> 1024 ms (open-ended; drawn as 2048 ms)'
        if key in ('duration','attack_time','decay_time','mean_duration','mean_period'): return f'{val*16} ms'
        if key=='period_jitter': return f'{val/255*100:.2f} % (encoded relative adjacent-period variation)'
        if key=='extra_count': return '3 or more' if val==3 else str(val)
        if key=='impulse_count': return '255 or more' if val==255 else str(val)
        if 'level' in key: return f'{val} level units (~{val*2} ADC RMS counts; quantized)' 
        return str(val)
    for key,val in s.items(): lines.append(f'  {key:22} {val:4} -> {fmt(key,val)}'+(' (derived)' if key=='high_share' else ''))
    lines.extend(['',f'  Decoder -3 dB level: {s["peak_level"]*181/256:.4f}',f'  Encoder rounded threshold: {(s["peak_level"]*181+128)//256}',
                  '  Actual reconstructed knots (local s | absolute s | level | incoming slope level/s):'])
    for i,(xx,yy) in enumerate(zip(x,y)):
        slope='-' if i==0 else f'{(yy-y[i-1])/(xx-x[i-1]):+.6f}'
        lines.append(f'    {xx:10.3f} | {t+xx:10.3f} | {yy:10.4f} | {slope}')
    lines.extend(['', 'NEIGHBOUR PACKETS (actual decoded payloads)'])
    for j in range(max(0,index-1),min(len(data),index+2)):
        tt,rr=data[j];dd=decode(bytes.fromhex(rr['payload_hex']));ss=dd.get('slow_envelope')
        if ss is None:continue
        ww=lambda v:'undefined' if v==4095 else f'{v*time_step(rr["interval_ms"]):.3f}s'
        lines.append(f'  {"CURRENT" if j==index else "PREVIOUS" if j<index else "NEXT"}: {tt:.3f}..{tt+rr["interval_ms"]/1000:.3f} s | start={ss["start_level"]} peak={ss["peak_level"]} end={ss["end_level"]} | peak_offset={ss["peak_offset"]*time_step(rr["interval_ms"]):.3f}s | widths={ww(ss["width_left"])}, {ww(ss["width_right"])} | {"lost" if rr.get("lost") else "received"}')
        if j==index-1:lines.append(f'    Boundary difference (current start - previous end): {s["start_level"]-ss["end_level"]:+d}')
        if j==index+1:lines.append(f'    Boundary difference (next start - current end): {ss["start_level"]-s["end_level"]:+d}')
    lines.extend(['',f'IMPULSE BLOCK: {imp["type"]}'])
    for key,val in imp.items():
        if key!='type':lines.append(f'  {key:22} {val:4} -> {fmt(key,val,True)}'+(' (derived)' if key=='high_share' else ''))
    lines.extend(['','Reconstructed impulse shapes (relative peak time / absolute level / rise / fall):'])
    shapes=impulse_shapes(imp,n,step)
    for p,a,l,rr in shapes:lines.append(f'  {p:.3f} s / {a} / {l:.3f} s / {rr:.3f} s')
    if not shapes:lines.append('  None')
    return '\n'.join(lines),d,(x,y)


class PacketViewer:
    def __init__(self, window, on_refresh=None, on_open_hex=None):
        self.window=window;self.on_refresh=on_refresh;self.on_open_hex=on_open_hex
        self.data=[];self.name='';self.index=-1;self.selected_time=0.;self.reference=None
        self.timeline_label='Packet timeline';self.report='';self.hex=None
        window.title('Packet inspector');window.geometry('1100x850');window.minsize(650,450)
        window.columnconfigure(0,weight=1);window.rowconfigure(3,weight=1)
        controls=ttk.Frame(window,padding=6);controls.grid(row=0,column=0,sticky='ew')
        self.prev=ttk.Button(controls,text='Previous packet',command=lambda:self.move(-1));self.prev.pack(side='left')
        self.next=ttk.Button(controls,text='Next packet',command=lambda:self.move(1));self.next.pack(side='left',padx=4)
        ttk.Button(controls,text='Latest',command=lambda:self.select(len(self.data)-1)).pack(side='left')
        self.follow=tk.BooleanVar(value=True)
        if on_refresh:
            ttk.Button(controls,text='Read main selection',command=on_refresh).pack(side='left',padx=4)
        else:
            ttk.Checkbutton(controls,text='Follow latest',variable=self.follow).pack(side='left',padx=4)
        self.label=ttk.Label(controls,text='No packet selected');self.label.pack(side='left',padx=6)
        ttk.Button(controls,text='Copy report',command=self.copy).pack(side='right')
        extra=ttk.Frame(window,padding=5);extra.grid(row=1,column=0,sticky='ew')
        self.status=ttk.Label(extra,text='');self.status.pack(fill='x')
        if on_open_hex:
            self.hex=ttk.Entry(extra);self.hex.pack(side='left',fill='x',expand=True)
            ttk.Button(extra,text='Open HEX',command=lambda:on_open_hex(self.hex.get())).pack(side='left')
        chart=ttk.Frame(window);chart.grid(row=2,column=0,sticky='ew')
        self.fig=Figure(figsize=(8,2.7),dpi=100);self.fig.subplots_adjust(left=.09,right=.98,bottom=.20,top=.88)
        self.ax=self.fig.add_subplot(111);self.canvas=FigureCanvasTkAgg(self.fig,master=chart)
        self.canvas.get_tk_widget().pack(fill='both',expand=True)
        NavigationToolbar2Tk(self.canvas,chart)
        body=ttk.Frame(window,padding=6);body.grid(row=3,column=0,sticky='nsew');body.rowconfigure(0,weight=1);body.columnconfigure(0,weight=1)
        self.text=tk.Text(body,wrap='none',font='TkFixedFont');self.text.grid(row=0,column=0,sticky='nsew')
        sy=ttk.Scrollbar(body,orient='vertical',command=self.text.yview);sy.grid(row=0,column=1,sticky='ns')
        sx=ttk.Scrollbar(body,orient='horizontal',command=self.text.xview);sx.grid(row=1,column=0,sticky='ew');self.text.configure(yscrollcommand=sy.set,xscrollcommand=sx.set)
        self.render()

    def set_packets(self, name, data, index, selected_time, reference=None, timeline_label='Packet timeline'):
        self.name=name;self.data=data;self.index=index;self.selected_time=selected_time
        self.reference=reference;self.timeline_label=timeline_label;self.render()

    def select(self,index):
        if not self.data:return
        self.index=min(len(self.data)-1,max(0,index));self.selected_time=self.data[self.index][0];self.render()

    def move(self,delta):
        self.select(self.index+delta)

    def copy(self):
        self.window.clipboard_clear();self.window.clipboard_append(self.report)

    def render(self):
        data=self.data;self.ax.clear()
        if not data or self.index<0:
            self.report='No packet covers the selected time.'
        else:
            t,r=data[self.index];n=r['interval_ms']/1000;step=time_step(r['interval_ms'])
            self.report,d,knots=packet_report(self.name,data,self.index,self.selected_time,self.timeline_label)
            if knots is not None:
                x,y=knots;tx,ty=reconstruct_with_impulses(d['slow_envelope'],d['impulse_block'],n,step,knots)
                cached=self.reference
                if cached is not None:
                    fx,fy,sx,sy,*_=cached
                    for xx,yy,label,color in ((fx,fy,'Input RMS','0.65'),(sx,sy,'Input slow','#3466ad')):
                        mask=(xx>=t)&(xx<=t+n);self.ax.plot(xx[mask]-t,yy[mask],color=color,lw=.8,label=label)
                    mask=(sx>=t)&(sx<=t+n)
                    if np.any(mask):
                        vv=sy[mask];xx=sx[mask]-t
                        self.report+=f'\n\nREFERENCE (cached ADC replay)\n  Maximum: {vv.max()} at first sampled offset {xx[np.argmax(vv)]:.3f} s\n  Start / end: {vv[0]} / {vv[-1]}\n'
                        self.report+='  Packet knot vs input slow (local s | decoded | interpolated input | difference):\n'
                        for k,level in zip(x,y):
                            real=np.interp(k,xx,vv);self.report+=f'    {k:10.3f} | {level:8.3f} | {real:8.3f} | {level-real:+.3f}\n'
                        if (vv[0],vv[-1],vv.max())!=(d['slow_envelope']['start_level'],d['slow_envelope']['end_level'],d['slow_envelope']['peak_level']):
                            self.report+='  WARNING: input replay and packet summary differ. Check the generating firmware/filter version.\n'
                elif self.on_refresh: self.report+='\n\nREFERENCE: enable Input ADC metrics in the main window and select this device, then Read main selection.'
                self.ax.plot(x,y,'o-',color='#198675',ms=4,label='Slow decoded knots');self.ax.plot(tx,ty,color='#c05a20',lw=1,label='With impulses')
                pts=[p for p in impulse_points(d['impulse_block'],n,step) if 0<=p[0]<n]
                if pts:self.ax.scatter([p[0] for p in pts],[p[1] for p in pts],marker='x',color='tab:red',label='Impulse maxima',zorder=4)
                self.ax.axvline(self.selected_time-t,color='black',ls='--',lw=.8,label='Selected time');self.ax.set_xlim(0,n);self.ax.set_ylim(bottom=0);self.ax.set_ylabel('Level code');self.ax.set_xlabel('Seconds within packet');self.ax.legend(fontsize=8,loc='best',ncol=2);self.ax.grid(alpha=.2)
            self.window.title(f'Packet inspector | {self.name} | {t:.3f} - {t+n:.3f} s')
        self.prev.state(['!disabled'] if self.index>0 else ['disabled']);self.next.state(['!disabled'] if data and self.index<len(data)-1 else ['disabled'])
        self.label.configure(text=f'Packet {self.index+1}/{len(data)}' if self.index>=0 and data else 'No packet selected')
        if data and self.index>=0 and self.hex is not None:
            self.hex.delete(0,'end');self.hex.insert(0,data[self.index][1]['payload_hex'])
        self.text.configure(state='normal');self.text.delete('1.0','end');self.text.insert('1.0',self.report);self.text.configure(state='disabled');self.canvas.draw_idle()


