"""Render measured movement without inventing positions at missing times."""
from math import hypot


def draw_drift(fig, drift, window, device):
    fig.clear()
    (position, speed), (components, deviation) = fig.subplots(2, 2)
    fig.subplots_adjust(left=.09,right=.85,bottom=.12,top=.92,wspace=.50,hspace=.45)
    def seconds(stamp):
        return (stamp - window.start).total_seconds()
    for key, points in drift.positions.items():
        if points:
            position.scatter([p.longitude for p in points], [p.latitude for p in points],
                             s=15 if key == device else 8,
                             alpha=1 if key == device else .6, label=key)
    position.set(title='Measured positions only',xlabel='Longitude (deg)',ylabel='Latitude (deg)')
    position.ticklabel_format(useOffset=False,axis='both')
    if position.get_legend_handles_labels()[0]:
        position.legend(loc='center left',bbox_to_anchor=(1.01,.5),fontsize=7,frameon=False)
    motions = drift.motions.get(device, [])
    common = drift.common_drift
    def dots(ax, values, function, label, **kwargs):
        if values:
            ax.scatter([seconds(p.end) for p in values], [function(p) for p in values],
                       label=label,s=14,**kwargs)
    dots(speed, motions, lambda p:p.speed_mps, device or 'Device')
    dots(speed, common, lambda p:p.speed_mps,'Group median',marker='x')
    speed.set(title='Mean horizontal speed',ylabel='m/s')
    dots(components,motions,lambda p:p.east_mps,'Device east')
    dots(components,motions,lambda p:p.north_mps,'Device north')
    dots(components,common,lambda p:p.east_mps,'Group east',marker='x')
    dots(components,common,lambda p:p.north_mps,'Group north',marker='x')
    components.set(title='Mean motion components',ylabel='m/s')
    lookup = {(s.start,s.end):s for s in common}
    comparable = [m for m in motions if (m.start,m.end) in lookup]
    def residual(m):
        c = lookup[(m.start,m.end)]
        return hypot(m.east_mps-c.east_mps,m.north_mps-c.north_mps)
    dots(deviation,comparable,residual,'Device deviation')
    deviation.set(title='Difference from group median',ylabel='m/s')
    for ax in (speed,components,deviation):
        ax.set(xlabel='Seconds from window start',xlim=(0,max(1,(window.end-window.start).total_seconds())))
        if ax.get_legend_handles_labels()[0]:
            ax.legend(loc='center left',bbox_to_anchor=(1.01,.5),fontsize=7,frameon=False)
        else:
            ax.text(.5,.5,'No comparable measurements',transform=ax.transAxes,ha='center',fontsize=9)
    for ax in (position,speed,components,deviation):
        ax.grid(alpha=.22)
    if not any(drift.positions.values()):
        position.text(.5,.5,'No measured positions',transform=position.transAxes,ha='center')
