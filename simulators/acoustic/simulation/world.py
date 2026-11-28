import numpy as np

def position(obj, t):
    t = np.asarray(t, dtype=float)
    if 'trajectory' in obj:
        points = obj['trajectory']
        times = [p['t_s'] for p in points]
        return np.stack([np.interp(t, times, [p['position_m'][k] for p in points]) for k in range(3)], axis=-1)
    return np.asarray(obj['position_m']) + t[..., None] * np.asarray(obj.get('drift_velocity_m_s', [0, 0, 0]))



def prepare_wind(config):
    """Generate deterministic drifting paths once, before sampling any sensor."""
    wind = config.get('wind', {})
    if not wind.get('enabled', False):
        return
    duration = float(config['simulation']['duration_s'])
    step = float(wind.get('step_s', 1.0))
    tau = float(wind.get('correlation_s', 8.0))
    mean = np.asarray(wind.get('velocity_m_s', [0, 0, 0]), dtype=float)
    common_sigma = np.asarray(wind.get('gust_rms_m_s', [0, 0, 0]), dtype=float)
    local_sigma = np.asarray(wind.get('local_rms_m_s', [0, 0, 0]), dtype=float)
    if step <= 0 or tau <= 0 or any(v.shape != (3,) for v in (mean, common_sigma, local_sigma)) or np.any(common_sigma < 0) or np.any(local_sigma < 0):
        raise ValueError('Invalid wind configuration')
    times = np.r_[np.arange(0, duration, step), duration]
    seed = int(config['simulation']['seed'])

    def velocity_noise(sigma, rng):
        result = np.empty((len(times), 3))
        result[0] = rng.normal(size=3)*sigma
        for i, dt in enumerate(np.diff(times), 1):
            a = np.exp(-dt/tau)
            result[i] = a*result[i-1]+np.sqrt(1-a*a)*sigma*rng.normal(size=3)
        return result

    common = velocity_noise(common_sigma, np.random.default_rng(np.random.SeedSequence([seed, 701])))
    for i, device in enumerate(config['devices']):
        if not device.get('wind_drift', 'trajectory' not in device):
            continue
        start = np.asarray(position(device, 0), dtype=float)
        local = velocity_noise(local_sigma, np.random.default_rng(np.random.SeedSequence([seed, 702, i])))
        velocity = mean+common+local+np.asarray(device.get('drift_velocity_m_s', [0, 0, 0]))
        displacement = np.cumsum((velocity[:-1]+velocity[1:])*.5*np.diff(times)[:,None], axis=0)
        path = np.vstack((start, start+displacement))
        device['trajectory'] = [{'t_s':float(t), 'position_m':p.tolist()} for t,p in zip(times,path)]
