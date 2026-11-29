"""Plot the original stored envelope alongside common-mode statistics."""
import numpy as np


def draw_background(fig, model, window, device, show_original=True,
                    show_common=True, show_difference=True):
    axes = fig.subplots(3, 1, sharex=True)
    a, b, c = axes
    fig.subplots_adjust(left=.11, right=.78, top=.88, bottom=.10, hspace=.24)
    labels = set()
    def label(name):
        if name in labels:
            return None
        labels.add(name)
        return name
    colors = ('#3466ad', '#bb742e', '#329467')
    for interval in model.intervals:
        t = interval.seconds + (interval.start - window.start).total_seconds()
        original = interval.original.get(device)
        if show_original and original is not None:
            a.plot(t, original, color='#3466ad', alpha=.85, label=label('Original RMS'))
        if show_common and np.any(np.isfinite(interval.level)):
            a.plot(t, interval.level, color='#bb742e', label=label('Network median'))
        if show_difference and original is not None:
            b.plot(t, original - interval.level, color='#329467', label=label('RMS minus median'))
        if show_common and interval.shares is not None:
            for i, name in enumerate(('Low', 'Mid', 'High')):
                c.plot([t[0], t[-1]], [interval.shares[i]*100]*2,
                       color=colors[i], label=label('Median '+name))
        if show_original and device in interval.original_shares:
            for i, name in enumerate(('Low', 'Mid', 'High')):
                c.plot([t[0], t[-1]], [interval.original_shares[device][i]*100]*2,
                       color=colors[i], linestyle='--', alpha=.8, label=label('Original '+name))
    a.set(ylabel='ADC RMS', ylim=(0, None))
    b.set_ylabel('Difference (ADC RMS)')
    b.axhline(0, color='gray', linewidth=.8)
    c.set(ylabel='Band share (%)', ylim=(-3, 103))
    c.set_xlabel('Seconds from ' + window.start.isoformat())
    a.set_xlim(0, max(1, (window.end-window.start).total_seconds()))
    for ax in axes:
        ax.grid(alpha=.22)
        if ax.get_legend_handles_labels()[0]:
            ax.legend(loc='center left', bbox_to_anchor=(1.02,.5), frameon=False, fontsize=8)
    if not model.intervals:
        a.text(.5, .5, 'No usable observations', transform=a.transAxes, ha='center')
    elif not any(np.any(np.isfinite(i.level)) for i in model.intervals):
        a.text(.5,.85,'Insufficient simultaneous devices', transform=a.transAxes, ha='center')
