"""Register independent, unverified records of already stored pulse observations.

No signal reanalysis, association between devices or source inference is performed.
"""
from .hypotheses import (EventHypothesis, HypothesisState, ObservationReference,
                         ParameterEstimate)
from .streams import stored_pulse_blocks


def _parameter(name, value, unit):
    return ParameterEstimate(name=name, value=None if value is None else float(value),
                             unit=unit)


def _record(device_id, row, part, peak, parameters, event_type):
    observation_id = row['id']
    frequency_fields = {}
    if part == 'single':
        frequency_fields = dict(
            observed_dominant_frequency_hz=row.get('single_dominant_frequency_hz'),
            observed_low_share=row.get('single_low_share'),
            observed_mid_share=row.get('single_mid_share'),
            observed_high_share=row.get('single_high_share'),
        )
    elif part in ('dual-1', 'dual-2'):
        peak_index = part[-1]
        frequency_fields = dict(observed_dominant_frequency_hz=
                                row.get(f'dual_dominant_frequency_{peak_index}_hz'))
    ref = ObservationReference(observation_id, device_id, part, peak, **frequency_fields)
    record = EventHypothesis(id=f'observed:{observation_id}:{part}',
                             type=event_type, observation=ref)
    state = HypothesisState(parameters=tuple(parameters), status='unverified')
    return record.record_revision(
        state, observation_ids=(observation_id,), accepted=True,
        reason='Registered stored observation; physical event not confirmed.',
        observation=ref, kind="registration")


def build_initial_hypotheses(streams):
    """Create one record per reported component; keep periodic blocks intact."""
    result = []
    seen = set()
    for device_id, stream in sorted(streams.items()):
        for row in stream.impulses:
            records = []
            for kind in stored_pulse_blocks(row):
                if kind == 'single':
                    records.append(_record(device_id, row, 'single',
                        row.get('single_peak_utc'), (
                            _parameter('observed_peak_level', row.get('single_peak_level'), 'ADC RMS'),
                        ), 'impulse'))
                elif kind == 'dual':
                    for i in (1, 2):
                        records.append(_record(device_id, row, f'dual-{i}',
                            row.get(f'dual_peak_{i}_utc'), (
                                _parameter('observed_peak_level', row.get(f'dual_peak_level_{i}'), 'ADC RMS'),
                            ), 'impulse'))
                elif kind == 'periodic':
                    records.append(_record(device_id, row, 'periodic',
                        row.get('first_peak_utc'), (
                            _parameter('observed_mean_peak_level', row.get('mean_peak_level'), 'ADC RMS'),
                            _parameter('observed_mean_period', row.get('mean_period_ms'), 'ms'),
                            _parameter('encoded_impulse_count', row.get('impulse_count'), 'count'),
                        ), 'periodic'))
            for record in records:
                if record.id not in seen:
                    seen.add(record.id)
                    result.append(record)
    return tuple(result)
