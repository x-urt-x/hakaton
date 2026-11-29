import numpy as np

RATE = 8000

from ..world import position

def motor_terms(source, t):
    """Amplitude and phase modulation shared by all receivers."""
    t = np.asarray(t, dtype=float)-source.get('start_s', 0)
    rate = float(source.get('motor_rate_hz', 40.0))
    depth = float(source.get('motor_am_depth', 0.25))
    fm = float(source.get('motor_fm_depth', 0.035))
    variation = float(source.get('motor_variation', 0.12))
    if rate <= 0 or not 0 <= depth <= 1 or not 0 <= fm < 0.5 or not 0 <= variation <= 1:
        raise ValueError('Invalid motor modulation parameters')
    phase = 2*np.pi*rate*t
    # Weak incommensurate modulation avoids an exactly repeating waveform.
    a = 1 + depth*(0.8*np.sin(phase)+0.2*np.sin(2*phase+0.7))
    a *= 1 + variation*(0.65*np.sin(2*np.pi*0.73*t)+0.35*np.sin(2*np.pi*1.17*t+0.8))
    # Integral of instantaneous relative frequency variation, in seconds.
    shift = -fm*np.cos(phase)/(2*np.pi*rate) - fm*variation*np.cos(2*np.pi*0.73*t)/(2*np.pi*0.73)
    ratio = 1 + fm*np.sin(phase) + fm*variation*np.sin(2*np.pi*0.73*t)
    return a, shift, ratio


class AcousticGenerator:
    def __init__(self, config, device, seed):
        self.cfg, self.device = config['acoustic'], device
        self.sources = config.get('sources', [])
        self.rng = np.random.default_rng(seed)
        self.common_seed = int(config['simulation']['seed'])
        self.gain = device.get('gain', 1.0)

    def blocks(self, start_ms, interval_ms):
        first = start_ms*8
        total = interval_ms*8
        for offset in range(0, total, 8192):
            samples = self.generate(first+offset, min(8192,total-offset))
            for i in range(0,len(samples),128):
                yield samples[i:i+128]

    def generate(self, start_sample, count):
        t = (start_sample + np.arange(count, dtype=np.float64)) / RATE
        receiver = position(self.device, t)
        c = self.cfg
        signal = self.rng.normal(0, c['local_noise_rms_adc'], count)
        # Shared deterministic background at identical sample times on all receivers.
        common = np.random.default_rng(np.random.SeedSequence([self.common_seed, start_sample]))
        signal += common.normal(0, c['global_noise_rms_adc'], count)
        for tone in c.get('background_tones', []):
            signal += tone['amplitude_adc'] * np.sin(2*np.pi*tone['frequency_hz']*t + tone.get('phase_rad',0))
        for source in self.sources:
            if source.get('sensor_type', 'acoustic') != 'acoustic':
                continue
            # Retarded source position; no reflections or terrain in this MVP.
            emit = t.copy()
            for _ in range(3):
                distance = np.linalg.norm(position(source, emit)-receiver, axis=-1)
                emit = t-distance/c['speed_of_sound_m_s']
            distance = np.linalg.norm(position(source, emit)-receiver, axis=-1)
            # Optional source-level overrides for synthetic demonstration scenarios.
            propagation = source.get('propagation', {})
            reference = float(propagation.get('reference_distance_m', c['reference_distance_m']))
            exponent = float(propagation.get('spreading_exponent', c['spreading_exponent']))
            absorption = float(propagation.get('absorption_per_km', c.get('absorption_per_km', 0.02)))
            gain = (reference/np.maximum(distance,c['minimum_distance_m']))**exponent
            relative = emit-source.get('start_s',0)
            active = (relative>=0) & (emit<source.get('end_s',float('inf')))
            kind = source.get('kind','tone')
            if kind == 'pulse':
                period = source.get('period_s',0)
                phase_time = np.mod(relative,period) if period>0 else relative
                length = source.get('pulse_duration_s',0.08)
                attack = float(source.get('attack_s',0.004))
                decay = float(source.get('decay_s',0.025))
                if not 0 < attack < length or decay <= 0:
                    raise ValueError('Pulse requires 0 < attack_s < pulse_duration_s and decay_s > 0')
                # Raised-cosine onset and tail avoid hard transitions in synthetic clicks.
                u = np.clip(phase_time/attack,0,1)
                rise = 0.5*(1-np.cos(np.pi*u))
                tail_time = min(attack, length-attack)
                v = np.clip((length-phase_time)/tail_time,0,1)
                tail = 0.5*(1-np.cos(np.pi*v))
                env = rise*np.exp(-np.maximum(phase_time-attack,0)/decay)*tail
                env *= active & (phase_time>=0) & (phase_time<length)
            elif kind in ('tone', 'motor'):
                fade = source.get('fade_s',0.2)
                env = active.astype(float)
                if fade>0:
                    env *= np.clip(relative/fade,0,1)*np.clip((source.get('end_s',float('inf'))-emit)/fade,0,1)
                mod = source.get('modulation_depth',0)
                if mod:
                    env *= 1+mod*np.sin(2*np.pi*source.get('modulation_hz',10)*emit)
            else:
                raise ValueError(f'Unknown acoustic source kind: {kind}')
            phase_time = emit
            if kind == "motor":
                amplitude, shift, _ = motor_terms(source, emit)
                env *= amplitude
                phase_time = emit+shift
            waveform = np.zeros(count)
            for tone in source['tones']:
                f = tone['frequency_hz']
                alpha = absorption*(f/1000)**2
                waveform += tone.get('weight',1)*np.sin(2*np.pi*f*phase_time+tone.get('phase_rad',0))*np.exp(-alpha*distance/1000)
            signal += gain*env*source['amplitude_adc']*waveform
        return np.clip(np.rint(self.device.get('adc_bias',512)+signal*self.gain),0,1023).astype(np.uint16)
