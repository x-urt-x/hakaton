"""Load externally authored review records; never infer or associate events."""
import json
from datetime import datetime
from .hypotheses import (EventHypothesis, HypothesisState, ParameterEstimate,
                         TimeBounds)
from .spatial_region import RegionCell, SpatialRegion


def _time(value):
    return None if value is None else datetime.fromisoformat(value.replace('Z', '+00:00'))


def _bounds(data):
    return TimeBounds(_time(data.get('lower')), _time(data.get('upper')))


def _region(data):
    if data is None:
        return None
    return SpatialRegion(data["coordinate_system"],
                         tuple(RegionCell(**cell) for cell in data["cells"]))


def _state(data):
    return HypothesisState(
        start=_bounds(data.get('start', {})), end=_bounds(data.get('end', {})),
        parameters=tuple(ParameterEstimate(**p) for p in data.get('parameters', [])),
        confidence=data.get('confidence'), status=data.get('status', 'draft'),
        region=_region(data.get('region')))


def load_review_records(path=None):
    if path is None:
        return ()
    with open(path, encoding='utf-8-sig') as file:
        data = json.load(file)
    if not isinstance(data, list):
        raise ValueError('Review file must contain a JSON array')
    records = []
    seen = set()
    for item in data:
        key = item['id']
        if not isinstance(key, str) or not key.strip() or key in seen:
            raise ValueError('Review IDs must be unique nonempty strings')
        seen.add(key)
        record = EventHypothesis(key, item['type'], _state(item.get('initial', {})))
        for entry in item.get('revisions', []):
            decision = entry['accepted']
            if type(decision) is not bool:
                raise ValueError('accepted must be boolean')
            record = record.record_revision(
                _state(entry['proposed']), observation_ids=entry.get('observation_ids', ()),
                accepted=decision, reason=entry['reason'])
        records.append(record)
    return tuple(records)


def format_state(state):
    def fmt(value):
        if value is None:
            return 'Unknown'
        return value.isoformat() if isinstance(value, datetime) else str(value)
    lines = [f'Status: {state.status}', f'Confidence: {fmt(state.confidence)}',
             f'Start: {fmt(state.start.lower)} .. {fmt(state.start.upper)}',
             f'End:   {fmt(state.end.lower)} .. {fmt(state.end.upper)}', '', 'Parameters:']
    for p in state.parameters:
        lines.append(f'{p.name}: {fmt(p.value)} {p.unit} | '
                     f'[{fmt(p.minimum)} .. {fmt(p.maximum)}] | confidence={fmt(p.confidence)}')
    lines.extend(['', 'Region:'])
    if state.region is None:
        lines.append('Unknown')
    else:
        lines.append(f'{state.region.coordinate_system} | cells={len(state.region.cells)}')
        if state.region.is_empty:
            lines.append('Empty region')
        for cell in state.region.cells:
            lines.append(f'x=[{cell.x_min} .. {cell.x_max}] y=[{cell.y_min} .. {cell.y_max}]')
    return '\n'.join(lines)


def format_observation_frequency(ref):
    """Display recorded frequency values without estimating missing measurements."""
    def fmt(value):
        return 'Unknown' if value is None else str(value)
    lines = [f'Dominant frequency (Hz): {fmt(ref.observed_dominant_frequency_hz)}']
    if ref.block_part == 'single':
        lines.extend(f'{name.title()} share: {fmt(getattr(ref, f"observed_{name}_share"))}'
                     for name in ('low', 'mid', 'high'))
    elif ref.block_part in ('dual-1', 'dual-2'):
        lines.append('Spectrum: Not provided by dual block')
    return '\n'.join(lines)
