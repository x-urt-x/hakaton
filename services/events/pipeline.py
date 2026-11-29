"""Read-only ingestion diagnostics; no event inference."""
from dataclasses import dataclass
from types import SimpleNamespace
from time import perf_counter
from common.observation_reader import load_rows
from .timeline import build_timelines
from .drift import DriftModel, build_drift
from .network import NetworkGraph, build_network
from .background import BackgroundModel, build_background, MIN_DEVICES
from .streams import build_streams
from .hypothesis_review import load_review_records
from .initial_hypotheses import build_initial_hypotheses
from .hypothesis_checks import (apply_checks, load_checks, build_pulse_measurements,
                                refine_observed_parameters, review_device_coverage)

@dataclass
class ProcessingWindow:
    start: object
    end: object

@dataclass
class DiagnosticResult:
    window: ProcessingWindow
    timelines: list
    messages: list
    drift: DriftModel
    network: NetworkGraph
    background: BackgroundModel
    streams: dict
    hypotheses: tuple = ()
    pulse_measurements: tuple = ()


def run_pipeline(args, window, reader=load_rows):
    messages = []
    def log(message):
        messages.append(message)
        print(message, flush=True)
    log(f'WINDOW {window.start.isoformat()} .. {window.end.isoformat()}')
    query = SimpleNamespace(source=args.source, session_id=args.session_id,
                            config=args.config, device=None,
                            start=window.start, end=window.end)
    t = perf_counter()
    rows = reader(query)
    log(f'LOAD rows={len(rows)} elapsed_ms={(perf_counter()-t)*1000:.1f}')
    t = perf_counter()
    timelines = build_timelines(rows, window.start, window.end)
    log(f'TIMELINES devices={len(timelines)} elapsed_ms={(perf_counter()-t)*1000:.1f}')
    duration = (window.end-window.start).total_seconds()
    for device in timelines:
        log(f'DEVICE {device.device_id} rows={len(device.rows)} '
            f'covered_s={device.covered_seconds:.3f}/{duration:.3f} '
            f'gaps={len(device.gaps)} overlap_s={device.overlap_seconds:.3f} '
            f'unresolved={device.unresolved} missing_acoustic={device.missing_acoustic}')
    t = perf_counter()
    drift = build_drift(timelines, window.start, window.end)
    log(f'DRIFT positions={sum(map(len, drift.positions.values()))} '
        f'motions={sum(map(len, drift.motions.values()))} '
        f'common_samples={len(drift.common_drift)} elapsed_ms={(perf_counter()-t)*1000:.1f}')
    for device in timelines:
        key = device.device_id
        log(f'MOTION {key} measured={len(drift.positions[key])} '
            f'unknown={drift.unknown_counts[key]} segments={len(drift.motions[key])} '
            f'skipped_pairs={drift.skipped_pairs[key]}')
    for sample in drift.common_drift:
        log(f'DRIFT_COMMON {sample.start.isoformat()} .. {sample.end.isoformat()} '
            f'devices={sample.device_count} east_mps={sample.east_mps:.3f} '
            f'north_mps={sample.north_mps:.3f} speed_mps={sample.speed_mps:.3f}')
    t = perf_counter()
    network = build_network(drift)
    log(f'NETWORK devices={len(network.devices)} snapshots={len(network.snapshots)} '
        f'edges={sum(len(s.edges) for s in network.snapshots)} elapsed_ms={(perf_counter()-t)*1000:.1f}')
    for s in network.snapshots:
        distances = [e.distance_m for e in s.edges]
        spread = (f' min_m={min(distances):.1f} max_m={max(distances):.1f}' if distances else '')
        log(f'NETWORK_SNAPSHOT {s.time.isoformat()} measured={len(s.positions)} '
            f'unknown={len(s.unknown)} ambiguous={len(s.ambiguous)} edges={len(s.edges)}' + spread)
    t = perf_counter()
    background = build_background(timelines, window.start, window.end)
    log(f'BACKGROUND intervals={len(background.intervals)} '
        f'insufficient={background.insufficient_intervals} skipped={background.skipped_rows} '
        f'clipped={background.excluded_clipping} duplicates={background.excluded_duplicates} '
        f'elapsed_ms={(perf_counter()-t)*1000:.1f}')
    for interval in background.intervals:
        level = interval.level
        median_range = ('unknown' if interval.device_count < MIN_DEVICES else
                        f'{level.min():.2f}..{level.max():.2f}')
        log(f'BACKGROUND_INTERVAL {interval.start.isoformat()} .. {interval.end.isoformat()} '
            f'devices={interval.device_count} spectrum_devices={interval.spectrum_count} '
            f'rms_range={median_range}')
    t = perf_counter()
    streams = build_streams(timelines, window.start, window.end, log=log)
    log(f'STREAMS devices={len(streams)} slow_rows={sum(len(s.slow) for s in streams.values())} '
        f'impulse_rows={sum(len(s.impulses) for s in streams.values())} '
        f'elapsed_ms={(perf_counter()-t)*1000:.1f}')
    for key, item in streams.items():
        log(f'STREAM_DEVICE {key} slow={len(item.slow)} impulse={len(item.impulses)} '
            f'missing_slow={item.missing_slow} invalid_interval={item.invalid_interval}')
    t = perf_counter()
    initial = build_initial_hypotheses(streams)
    log(f'INITIAL_HYPOTHESES total={len(initial)} '
        f'impulse={sum(h.type == "impulse" for h in initial)} '
        f'periodic={sum(h.type == "periodic" for h in initial)} '
        f'elapsed_ms={(perf_counter()-t)*1000:.1f}')
    for key in streams:
        log(f'INITIAL_DEVICE {key} records={sum(h.observation.device_id == key for h in initial)}')
    manual = load_review_records(getattr(args, 'review_file', None))
    if any(h.id.startswith('observed:') for h in manual):
        raise ValueError('Manual hypothesis IDs cannot use the reserved observed: prefix')
    pulse_measurements = build_pulse_measurements(streams)
    initial = refine_observed_parameters(initial, pulse_measurements)
    hypotheses = apply_checks(initial + manual, load_checks(getattr(args, "checks_file", None)))
    hypotheses = review_device_coverage(hypotheses, pulse_measurements,
                                        (t.device_id for t in timelines))
    log(f'REVIEW records={len(hypotheses)} revisions={sum(len(h.history) for h in hypotheses)}')
    for h in hypotheses:
        log(f'REVIEW_RECORD {h.id} type={h.type} status={h.state.status} revisions={len(h.history)}')
    log(f'PULSE_MEASUREMENTS total={len(pulse_measurements)} '
        f'invalid={sum(m.status == "Invalid" for m in pulse_measurements)} '
        f'incomplete={sum(m.status == "Incomplete" for m in pulse_measurements)}')
    log('DONE read-only diagnostics')
    return DiagnosticResult(window,timelines,messages,drift,network,background,streams,hypotheses,pulse_measurements)
