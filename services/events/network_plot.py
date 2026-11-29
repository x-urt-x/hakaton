"""Read-only visualization of measured device topology."""
from math import cos, radians


def draw_network(fig, network, window, device, index, radius_m=None, selected_only=False):
    """Filter displayed links only; do not modify the underlying graph."""
    fig.clear()
    position, counts = fig.subplots(1,2)
    fig.subplots_adjust(left=.09,right=.94,bottom=.18,top=.89,wspace=.36)
    position.set(title='Measured device topology',xlabel='Longitude (deg)',ylabel='Latitude (deg)')
    counts.set(title='Coordinate availability',xlabel='Seconds from window start',ylabel='Devices')
    for ax in (position,counts):
        ax.grid(alpha=.22)
    counts.set_xlim(0,max(1,(window.end-window.start).total_seconds()))
    counts.set_ylim(0,max(1,len(network.devices)+.5))
    if not network.snapshots:
        position.text(.5,.5,'No measured positions',ha='center',transform=position.transAxes)
        counts.text(.5,.5,'No snapshots',ha='center',transform=counts.transAxes)
        return
    snap = network.snapshots[max(0,min(index,len(network.snapshots)-1))]
    times = [(s.time-window.start).total_seconds() for s in network.snapshots]
    counts.scatter(times,[len(s.positions) for s in network.snapshots],label='Measured',s=18)
    counts.scatter(times,[len(s.unknown) for s in network.snapshots],label='Unknown',s=18,marker='x')
    counts.axvline((snap.time-window.start).total_seconds(),color='gray',linestyle='--',alpha=.6)
    counts.legend(loc='upper center',bbox_to_anchor=(.5,-.17),ncol=2,frameon=False,fontsize=8)
    if not snap.positions:
        position.text(.5,.5,'No unambiguous positions',ha='center',transform=position.transAxes)
        return
    first = next(iter(snap.positions.values()))
    def xy(p):
        return first.longitude+(p.longitude-first.longitude+180)%360-180,p.latitude
    shown = 0
    for e in snap.edges:
        if radius_m is not None and e.distance_m > radius_m:
            continue
        if (selected_only or len(snap.positions) > 20) and device not in (e.a, e.b):
            continue
        shown += 1
        x,y = xy(snap.positions[e.a]),xy(snap.positions[e.b])
        selected = device in (e.a,e.b)
        position.plot([x[0],y[0]],[x[1],y[1]],color='C0' if selected else 'gray',
                      linewidth=1.2 if selected else .5,alpha=.7 if selected else .25)
    for key,p in snap.positions.items():
        x,y=xy(p)
        position.scatter(x,y,s=40 if key==device else 20,color='C1' if key==device else 'C0',zorder=3)
        position.annotate(key,(x,y),xytext=(4,4),textcoords='offset points',fontsize=8)
    position.ticklabel_format(useOffset=False,axis='both')
    # Local display aspect correction; edges retain independently calculated distances.
    mean_lat=sum(p.latitude for p in snap.positions.values())/len(snap.positions)
    position.set_aspect(1/max(.01,abs(cos(radians(mean_lat)))),adjustable='datalim')
    position.set_title(f'{snap.time.isoformat()}\nMeasured {len(snap.positions)}/{len(network.devices)}; links shown {shown}/{len(snap.edges)}', fontsize=10)
    notes = ['Display filter only; graph unchanged.', 'Edges connect simultaneous measurements.']
    if device and device not in snap.positions:
        notes.append(f'{device}: position unavailable at this snapshot.')
    if len(snap.positions) > 20 and not selected_only:
        notes.append('Large snapshot: selected links only.')
    fig.text(.09, .025, ' '.join(notes), fontsize=8, wrap=True)
