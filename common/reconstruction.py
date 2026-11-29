"""Shared reconstruction of the existing acoustic packet format."""
import numpy as np

def time_step(interval_ms):
    return .016 if interval_ms <= 65520 else .048


def envelope_centers(duration):
    # Diagnostic band energy is still calculated over disjoint groups.
    starts = np.arange(0, round(duration*1000), 256, dtype=np.int64)
    ends = np.minimum(starts+256, round(duration*1000))
    return (starts+ends)/2000.0


def envelope_times(duration):
    # Slow filtered estimates are stamped at the end of their median window.
    ms=round(duration*1000)
    return np.r_[np.arange(0,ms,256,dtype=np.int64),ms]/1000.0


def reconstruct(s, duration, step):
    times=envelope_times(duration)
    p=s['peak_level']
    # Recover the sampled timestamp from the quantized offset.
    # Resolve a possible final-bin tie in favor of a matching endpoint.
    codes=np.floor(times/step+0.5+1e-8).astype(int)
    candidates=np.flatnonzero(codes==s['peak_offset'])
    if len(candidates) and candidates[0]==0 and p==s['start_level']:
        peak=0.
    elif len(candidates) and candidates[-1]==len(times)-1 and p==s['end_level']:
        peak=duration
    else:
        peak=times[np.argmin(np.abs(times-s['peak_offset']*step))]
    knots={0.:s['start_level'],duration:s['end_level']}
    for key,sign in [('width_left',-1),('width_right',1)]:
        width=s[key];t=peak+sign*width*step
        if width!=4095 and 0<t<duration and t!=peak:
            knots[t]=p*181/256
    if 0<peak<duration:knots[peak]=p
    x=sorted(knots)
    return np.array(x),np.array([knots[t] for t in x])


def reconstruct_stored_envelope(row):
    """Return relative seconds and ADC RMS from normalized database fields.

    Endpoint levels are measured; interior crossing levels are approximate.
    Missing peak time cannot be recovered from normalized rows.
    """
    start = row['observation_start_utc']
    end = row['observation_end_utc']
    levels = (row['slow_start_level'], row['slow_end_level'], row['slow_peak_level'])
    if start is None or end is None or any(v is None for v in levels):
        return np.array([]), np.array([])
    duration = (end - start).total_seconds()
    if duration <= 0:
        return np.array([]), np.array([])
    first, last, peak_level = levels
    knots = {0.: first, duration: last}
    peak = row['slow_peak_utc']
    if peak is not None:
        t_peak = (peak - start).total_seconds()
        if 0 <= t_peak <= duration:
            for key, sign in [('slow_left_utc', -1), ('slow_right_utc', 1)]:
                value = row[key]
                if value is None:
                    continue
                t = (value - start).total_seconds()
                if 0 < t < duration and sign * (t - t_peak) > 0:
                    knots[t] = peak_level * 181 / 256
            if 0 < t_peak < duration:
                knots[t_peak] = peak_level
    times = sorted(knots)
    return np.array(times), np.array([knots[t] for t in times])


def impulse_points(imp,duration,step):
    kind=imp['type']
    if kind=='single':
        return [(imp['peak_offset']*step,imp['peak_level'],False,imp['dominant_frequency']*62.5)]
    if kind=='dual':
        return [(imp[f'peak_offset_{i}']*step,imp[f'peak_level_{i}'],False,imp[f'dominant_frequency_{i}']*62.5) for i in (1,2)]
    if kind=='periodic':
        first=imp['first_peak_offset']*step;period=imp['mean_period']*.016
        return [(first+i*period,imp['mean_peak_level'],True,imp['dominant_frequency']*62.5) for i in range(imp['impulse_count']) if first+i*period<duration and (period>0 or i==0)]
    return []


def impulse_shapes(imp, duration, step):
    """Return peak time, absolute RMS code, rise and fall time in seconds."""
    kind = imp['type']
    if kind == 'single':
        rise = imp['attack_time']*.016
        fall = imp['decay_time']*.016
        if rise+fall == 0:
            fall = max(.016, imp['duration']*.016)
        # Zero means the edge is unresolved at the 16 ms block resolution.
        # Give each edge a local baseline knot so linear plotting cannot
        # connect a short peak to a distant slow-envelope knot.
        rise = max(.016, rise)
        fall = max(.016, fall)
        return [(imp['peak_offset']*step, imp['peak_level'], rise, fall)]
    if kind == 'dual':
        result = []
        for i in (1, 2):
            width = .016*(2**imp[f'duration_{i}'])
            result.append((imp[f'peak_offset_{i}']*step, imp[f'peak_level_{i}'], width/2, width/2))
        return result
    if kind == 'periodic':
        half = max(.016, imp['mean_duration']*.016)/2
        return [(t, level, half, half) for t,level,_,_ in impulse_points(imp,duration,step)]
    return []


def reconstruct_with_impulses(slow, imp, duration, step, baseline=None):
    x,y = reconstruct(slow,duration,step) if baseline is None else baseline
    shapes=[(p,a,l,r) for p,a,l,r in impulse_shapes(imp,duration,step) if 0<=p<duration]
    # Exact knots instead of drawing thousands of redundant interpolated points.
    t=np.unique(np.r_[x,0.,duration,[v for p,a,l,r in shapes for v in (max(0,p-l),p,min(duration,p+r))]])
    bg=np.interp(t,x,y);total=bg.copy()
    for p,a,l,r in shapes:
        i=np.searchsorted(t,max(0,p-l));j=np.searchsorted(t,min(duration,p+r),side='right')
        local=t[i:j]; peak_bg=np.interp(p,x,y)
        excess=max(0,a-peak_bg);shape=np.zeros_like(local)
        if l>0:
            mask=local<p;shape[mask]=np.maximum(0,1-(p-local[mask])/l)
        if r>0:
            mask=local>p;shape[mask]=np.maximum(0,1-(local[mask]-p)/r)
        shape[local==p]=1
        total[i:j]=np.maximum(total[i:j],bg[i:j]+excess*shape)
    return t,total


