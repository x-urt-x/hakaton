"""Load externally authored review records; never infer or associate events."""
import json
from datetime import datetime
from .hypotheses import (EventHypothesis, HypothesisState, ParameterEstimate,
                         TimeBounds)


def _time(value):
    return None if value is None else datetime.fromisoformat(value.replace('Z', '+00:00'))


def _bounds(data):
    return TimeBounds(_time(data.get('lower')), _time(data.get('upper')))


def _state(data):
    return HypothesisState(
        start=_bounds(data.get('start', {})), end=_bounds(data.get('end', {})),
        parameters=tuple(ParameterEstimate(**p) for p in data.get('parameters', [])),
        confidence=data.get('confidence'), status=data.get('status', 'draft'))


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
    return '\n'.join(lines)
