"""Visualize packet-level acoustic summary types, independently of event inference."""
from collections import Counter
from common.reconstruction import reconstruct_stored_envelope
from .streams import stored_pulse_blocks, PULSE_KINDS


def draw_streams(fig, streams, window, device):
    a, b, c = fig.subplots(3, 1, sharex=False)
    fig.subplots_adjust(left=.13, right=.78, top=.88, bottom=.10, hspace=.5)
    item = streams.get(device)
    duration = max(1, (window.end-window.start).total_seconds())
    if item is not None:
        for row in item.slow:
            x, y = reconstruct_stored_envelope(row)
            if len(x):
                t = (row['observation_start_utc']-window.start).total_seconds()
                a.plot(t+x, y, color='#3466ad')
        if not a.lines:
            a.text(.5, .5, 'No stored slow envelope', transform=a.transAxes, ha='center')
        kinds = PULSE_KINDS
        colors = ('#3466ad', '#bb742e', '#329467')
        for row in item.impulses:
            start = max(row['observation_start_utc'], window.start)
            end = min(row['observation_end_utc'], window.end)
            t = (start-window.start).total_seconds()
            for kind in stored_pulse_blocks(row):
                y = kinds.index(kind)
                b.broken_barh([(t,(end-start).total_seconds())], (y-.32,.64),
                              facecolors=colors[y], alpha=.8)
        if not item.impulses:
            b.text(.5, .5, 'No stored impulse blocks', transform=b.transAxes, ha='center')
        counts = Counter(kind for row in item.impulses for kind in stored_pulse_blocks(row))
        c.bar(kinds, [counts[k] for k in kinds], color=colors)
    else:
        for ax in (a, b, c):
            ax.text(.5, .5, 'No observations', transform=ax.transAxes, ha='center')
    a.set(ylabel='ADC RMS', title='Stored slow envelope', xlim=(0,duration), ylim=(0,None))
    b.set(yticks=[0,1,2], yticklabels=['Single','Dual','Periodic'],
          ylim=(-.6,2.6), xlim=(0,duration), title='Packet intervals by stored pulse type',
          xlabel='Seconds from window start')
    c.set(ylabel='Packets', title='Stored impulse blocks (not physical events)')
    for ax in (a,b,c):
        ax.grid(axis='y', alpha=.22)
