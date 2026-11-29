"""Shared diagnostic plotting of stored observations."""
from datetime import timezone, timedelta
from common.reconstruction import reconstruct_stored_envelope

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


