"""Apply explicit review assessments in order; no physical inference is performed."""
import json
from dataclasses import dataclass, replace
from math import isfinite
from .streams import stored_pulse_blocks
from .hypotheses import FeatureCheck, ParameterEstimate
from .hypothesis_review import _bounds, _region

FEATURES = ('Level', 'Timing', 'Frequency')


def reference_key(ref):
    return ref.device_id, ref.observation_id, ref.block_part


def patch_state(state, patch):
    """Preserve all fields absent from a partial proposal."""
    allowed = {'start', 'end', 'parameters', 'status', 'region'}
    if not isinstance(patch, dict) or set(patch) - allowed:
        raise ValueError('Invalid proposal fields; confidence is not inferred')
    changes = {}
    for key in ('start', 'end'):
        if key in patch:
            changes[key] = _bounds(patch[key])
    if 'region' in patch:
        changes['region'] = _region(patch['region'])
    if 'status' in patch:
        changes['status'] = patch['status']
    if 'parameters' in patch:
        updates = {}
        for entry in patch['parameters']:
            p = ParameterEstimate(**entry)
            if p.name in updates:
                raise ValueError('Duplicate parameter in proposal')
            updates[p.name] = p
        parameters = {p.name: p for p in state.parameters}
        parameters.update(updates)
        changes['parameters'] = tuple(parameters.values())
    return replace(state, **changes)


def apply_checks(hypotheses, entries):
    """Apply supplied decisions and retain all rejected or unknown proposals."""
    if not isinstance(entries, list):
        raise ValueError('Checks file must contain an array')
    records = {h.id: h for h in hypotheses}
    references = {reference_key(h.observation): h.observation for h in hypotheses
                  if h.observation is not None}
    for entry in entries:
        h = records[entry['hypothesis_id']]
        if h.type != 'impulse':
            raise ValueError('Only impulse reviews are supported')
        if type(entry['base_revision']) is not int or entry['base_revision'] != len(h.history):
            raise ValueError(f'Stale proposal for {h.id}')
        ref = references[(entry['device_id'], entry['observation_id'], entry['block_part'])]
        if ref.block_part not in ('single', 'dual-1', 'dual-2'):
            raise ValueError('Expected an impulse observation')
        if any(r.status == 'accepted' and r.observation == ref for r in h.history):
            raise ValueError(f'Observation already accepted for {h.id}')
        checks = tuple(FeatureCheck(**item) for item in entry['checks'])
        if sorted(c.name for c in checks) != sorted(FEATURES):
            raise ValueError('Exactly one check per feature is required')
        checks = tuple(next(c for c in checks if c.name == name) for name in FEATURES)
        decision = entry['decision']
        if decision not in ('accepted', 'rejected', 'unknown'):
            raise ValueError('Invalid review decision')
        if decision == 'accepted' and (any(c.status == 'conflict' for c in checks)
                                      or all(c.status == 'unknown' for c in checks)):
            raise ValueError('Cannot accept a conflicting or entirely unknown review')
        proposed = patch_state(h.state, entry.get('proposed', {}))
        records[h.id] = h.record_revision(
            proposed, observation_ids=(ref.observation_id,), observation=ref,
            accepted={'accepted': True, 'rejected': False, 'unknown': None}[decision],
            reason=entry['reason'], checks=checks)
    return tuple(records.values())


def load_checks(path):
    if path is None:
        return []
    with open(path, encoding='utf-8-sig') as file:
        return json.load(file)


def diagnostic_rows(hypothesis, device_ids):
    """Return display rows; unreviewed devices are not negative evidence."""
    rows = []
    for revision in hypothesis.history:
        ref = revision.observation
        if revision.device_id is None:
            continue
        checks = {c.name: c for c in revision.checks}
        def display(name):
            c = checks.get(name)
            if c is None:
                return '—'
            return c.status if c.score is None else f'{c.score:.3f} ({c.status})'
        decision = ('Initial' if revision.kind == 'registration' else
                    f'Input: {revision.status}' if revision.kind == 'measurement_validation' else revision.status)
        rows.append((revision.revision, revision.device_id,
                     f'{ref.observation_id}:{ref.block_part}' if ref else '—',
                     *(display(name) for name in FEATURES), decision, revision.reason))
    reviewed = {row[1] for row in rows}
    rows.extend((None, device, '—', '—', '—', '—', 'Not reviewed', 'No review supplied')
                for device in sorted(set(device_ids) - reviewed))
    return tuple(rows)


@dataclass(frozen=True)
class PulseMeasurement:
    device_id: str
    observation_id: int
    part: str
    peak_utc: object
    level: object
    frequency: object
    spectrum: tuple
    status: str
    reason: str


def build_pulse_measurements(streams):
    """Validate recorded fields independently, without associating events."""
    measurements = []
    for device_id, stream in sorted(streams.items()):
        for row in stream.impulses:
            for kind in stored_pulse_blocks(row):
                if kind not in ('single', 'dual'):
                    continue
                for index in ((None,) if kind == 'single' else (1, 2)):
                    part = 'single' if index is None else f'dual-{index}'
                    if index is None:
                        peak = row.get('single_peak_utc')
                        level = row.get('single_peak_level')
                        frequency = row.get('single_dominant_frequency_hz')
                        spectrum = tuple(row.get(f'single_{band}_share') for band in ('low', 'mid', 'high'))
                    else:
                        peak = row.get(f'dual_peak_{index}_utc')
                        level = row.get(f'dual_peak_level_{index}')
                        frequency = row.get(f'dual_dominant_frequency_{index}_hz')
                        spectrum = ()
                    invalid = []
                    missing = []
                    notes = []
                    def check_number(value, name, predicate):
                        if value is None:
                            missing.append(f'{name} missing')
                        elif not isfinite(value) or not predicate(value):
                            invalid.append(f'{name} outside stored range')
                    check_number(level, 'Level', lambda x: 0 <= x <= 510)
                    check_number(frequency, 'Frequency', lambda x: x > 0)
                    if peak is None:
                        missing.append('Peak UTC missing')
                    elif peak.utcoffset() is None:
                        invalid.append('Peak UTC has no timezone')
                    elif not row['observation_start_utc'] <= peak <= row['observation_end_utc']:
                        invalid.append('Peak UTC outside acquisition interval')
                    if spectrum:
                        for band, value in zip(('Low', 'Mid', 'High'), spectrum):
                            check_number(value, f'{band} share', lambda x: 0 <= x <= 1)
                    else:
                        notes.append('Spectrum not encoded for Dual')
                    if row.get('clipping') is True:
                        notes.append('Acoustic block clipping flag set')
                    elif row.get('clipping') is None:
                        missing.append('Clipping flag missing')
                    status = ('Invalid' if invalid else 'Incomplete' if missing else
                              'Clipped block' if row.get('clipping') else 'Present')
                    reason = '; '.join(invalid + missing + notes) or 'Stored fields present and within schema ranges'
                    measurements.append(PulseMeasurement(device_id, row['id'], part, peak,
                                                         level, frequency, spectrum, status, reason))
    return tuple(measurements)


def refine_observed_parameters(hypotheses, measurements):
    """Record input validation and observed values, never physical source estimates."""
    indexed = {(m.device_id, m.observation_id, m.part): m for m in measurements}
    result = []
    for h in hypotheses:
        ref = h.observation
        if h.type != 'impulse' or ref is None:
            result.append(h)
            continue
        m = indexed.get(reference_key(ref))
        if m is None:
            result.append(h.record_revision(h.state, observation_ids=(ref.observation_id,),
                accepted=None, reason='Input validation: measurement unavailable',
                observation=ref, kind='measurement_validation'))
            continue
        if m.status != 'Present':
            result.append(h.record_revision(h.state, observation_ids=(ref.observation_id,),
                accepted=False if m.status == 'Invalid' else None,
                reason=f'Input validation: {m.status}; {m.reason}',
                observation=ref, kind='measurement_validation'))
            continue
        values = {'observed_peak_level': (m.level, 'ADC RMS'),
                  'observed_dominant_frequency_hz': (m.frequency, 'Hz')}
        values.update((f'observed_{band}_share', (value, 'fraction'))
                      for band, value in zip(('low', 'mid', 'high'), m.spectrum))
        proposed = patch_state(h.state, {'parameters': [
            {'name': name, 'value': float(value), 'unit': unit}
            for name, (value, unit) in values.items() if value is not None]})
        result.append(h.record_revision(proposed, observation_ids=(ref.observation_id,),
            accepted=True, reason='Input validation: stored measurements verified; '
            'observed parameters only, source properties and compatibility not assessed',
            observation=ref, kind='measurement_validation'))
    return tuple(result)



def review_device_coverage(hypotheses, measurements, device_ids):
    """Record device-level input availability for every impulse hypothesis.

    Existing explicit review decisions are retained. Devices without a supplied
    review are visited once; no candidate is associated or physically assessed.
    """
    devices = tuple(sorted(set(device_ids)))
    counts = {device: {} for device in devices}
    for measurement in measurements:
        if measurement.device_id not in counts:
            continue
        statuses = counts[measurement.device_id]
        statuses[measurement.status] = statuses.get(measurement.status, 0) + 1
    result = []
    for h in hypotheses:
        if h.type != 'impulse' or h.observation is None:
            result.append(h)
            continue
        reviewed = {r.device_id for r in h.history
                    if r.kind in ('review', 'device_coverage')}
        for device in devices:
            if device == h.observation.device_id or device in reviewed:
                continue
            statuses = counts[device]
            total = sum(statuses.values())
            if not total:
                reason = 'No recorded impulse measurements on this device in the processing window.'
            else:
                summary = ', '.join(f'{name}={count}' for name, count in sorted(statuses.items()))
                reason = (f'{total} recorded impulse measurement(s) in window ({summary}). '
                          'No supplied compatibility assessment; no observation associated.')
            checks = tuple(FeatureCheck(name, 'unknown', reason) for name in FEATURES)
            h = h.record_revision(h.state, accepted=None, reason=reason,
                                  checks=checks, kind='device_coverage',
                                  reviewed_device_id=device)
        result.append(h)
    return tuple(result)
