import argparse
import json
import multiprocessing
import os
from concurrent.futures import ProcessPoolExecutor, as_completed
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
from .simulation.registry import SENSORS
from .simulation.world import position, prepare_wind
from common.packet_decoder import decode

ROOT = Path(__file__).resolve().parent


def write_line(f, obj):
    f.write(json.dumps(obj, ensure_ascii=False, separators=(',', ':')) + '\n')


def generate_device(cfg, output, device_index, origin, interval_ms, window_count):
    # A worker owns the generator and processor for the entire timeline.
    s = cfg['simulation']
    d = cfg['devices'][device_index]
    generator, processor = SENSORS[d['sensor_type']]
    g = generator(cfg, d, int(s['seed']) + device_index + 1)
    p = processor(cfg)
    save_raw = s.get('save_raw_adc', True) and d['sensor_type'] == 'acoustic'
    raw_name = f'raw_{device_index}.u16'
    payloads = []
    try:
        with ((output / raw_name).open('wb') if save_raw else nullcontext()) as raw:
            for index in range(window_count):
                dt = origin + timedelta(milliseconds=index * interval_ms)
                start_ms = (dt.minute * 60 + dt.second) * 1000 + dt.microsecond // 1000
                p.begin(interval_ms, start_ms)
                for block in g.blocks(index * interval_ms, interval_ms):
                    if raw is not None:
                        raw.write(block.astype('<u2', copy=False).tobytes())
                    p.feed(block)
                payloads.append(p.finish())
    finally:
        p.close()
    return device_index, payloads


def worker_count(requested, device_count):
    if requested < 0:
        raise ValueError('workers must be non-negative')
    if requested == 0:
        cpu_count = getattr(os, 'process_cpu_count', os.cpu_count)
        requested = cpu_count() or 1
    # ProcessPoolExecutor on Windows accepts at most 61 workers.
    limit = 61 if os.name == 'nt' else requested
    return max(1, min(requested, limit, device_count))


def generate(cfg, output, workers=0):
    s = cfg['simulation']
    interval_ms = int(s['interval_ms'])
    if not 0 < interval_ms <= 180000 or s['duration_s'] * 1000 % interval_ms:
        raise ValueError('duration_s must contain whole observation intervals (up to 180 seconds)')
    origin = datetime.fromisoformat(s['start_utc'].replace('Z', '+00:00')).astimezone(timezone.utc)
    if origin.microsecond % 1000:
        raise ValueError('start_utc must be aligned to milliseconds')
    devices = cfg['devices']
    window_count = int(s['duration_s'] * 1000 // interval_ms)
    for d in devices:
        if d['sensor_type'] not in SENSORS:
            raise ValueError(f"Unknown sensor type: {d['sensor_type']}")
    count = worker_count(workers, len(devices))
    prepare_wind(cfg)

    # Build once in the parent, before any worker can load the DLL.
    if any(d['sensor_type'] == 'acoustic' for d in devices):
        from .build import build, needs_build
        if needs_build():
            build()

    output.mkdir(parents=True, exist_ok=True)
    for old in output.glob('raw_*.u16'):
        old.unlink()
    (output / 'raw_manifest.json').unlink(missing_ok=True)
    raw_manifest = {
        d['id']: {'file': f'raw_{i}.u16', 'sample_rate_hz': 8000, 'dtype': '<u2'}
        for i, d in enumerate(devices)
        if s.get('save_raw_adc', True) and d['sensor_type'] == 'acoustic'
    }

    print(f'Workers: {count}; devices: {len(devices)}; windows per device: {window_count}', flush=True)
    results = {}
    if count == 1:
        for i in range(len(devices)):
            idx, payloads = generate_device(cfg, output, i, origin, interval_ms, window_count)
            results[idx] = payloads
            print(f'Device {devices[idx]["id"]}: {len(payloads)} packets generated ({len(results)}/{len(devices)})', flush=True)
    else:
        # Use spawn on all platforms to avoid inheriting native processor state.
        with ProcessPoolExecutor(max_workers=count, mp_context=multiprocessing.get_context('spawn')) as pool:
            futures = {pool.submit(generate_device, cfg, output, i, origin, interval_ms, window_count): i
                       for i in range(len(devices))}
            for future in as_completed(futures):
                idx, payloads = future.result()
                results[idx] = payloads
                print(f'Device {devices[idx]["id"]}: {len(payloads)} packets generated ({len(results)}/{len(devices)})', flush=True)

    with (output / 'ground_truth.jsonl').open('w', encoding='utf-8') as truth:
        truth_step = float(s.get('truth_step_s', 1.0))
        if truth_step <= 0:
            raise ValueError('truth_step_s must be positive')
        times = list(np.arange(0, float(s['duration_s']), truth_step)) + [float(s['duration_s'])]
        for t in times:
            write_line(truth, {'time_s': t, 'devices': {d['id']: position(d, t).tolist() for d in devices},
                              'sources': {src['id']: position(src, t).tolist() for src in cfg.get('sources', [])}})

    # Keep communication RNG calls and tie ordering identical to the old loop.
    rng = np.random.default_rng(s['seed'])
    comm = cfg.get('communication', {})
    rows = []
    for index in range(window_count):
        t = index * interval_ms / 1000
        dt = origin + timedelta(seconds=t)
        for i, d in enumerate(devices):
            payload = results[i][index]
            delay = float(rng.uniform(comm.get('delay_min_s', 0), comm.get('delay_max_s', 300)))
            received = dt + timedelta(milliseconds=interval_ms, seconds=delay)
            row = {'device_id': d['id'], 'sensor_type': d['sensor_type'], 'message_date_utc': received.isoformat(),
                   'observation_start_utc': dt.isoformat(), 'interval_ms': interval_ms,
                   'simulated_position_m': position(d, t + interval_ms / 2000).tolist(),
                   'payload_hex': payload.hex(), 'decoded': decode(payload)}
            lost = rng.random() < comm.get('loss_probability', 0)
            rows.append((received, lost, row))

    rows.sort(key=lambda x: x[0])
    with (output / 'packets.jsonl').open('w', encoding='utf-8') as packets, (output / 'observations.jsonl').open('w', encoding='utf-8') as obs:
        for _, lost, row in rows:
            write_line(obs, {**row, 'lost': bool(lost)})
            if not lost:
                write_line(packets, {k: v for k, v in row.items() if k not in ('decoded', 'observation_start_utc')})
    (output / 'raw_manifest.json').write_text(json.dumps(raw_manifest, indent=2), encoding='utf-8')
    (output / 'scenario.json').write_text(json.dumps(cfg, indent=2, ensure_ascii=False), encoding='utf-8')
    print(f'{len(rows)} observations; {sum(not x[1] for x in rows)} received; output: {output}')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--config', type=Path, default=ROOT / 'config.json')
    parser.add_argument('--output', type=Path, default=ROOT / 'output')
    parser.add_argument('--mode', choices=['generate', 'view'], default='generate')
    parser.add_argument('--device', default=None)
    parser.add_argument('--save-raw', action='store_true', help='Save input ADC samples even if disabled in config')
    parser.add_argument('--workers', type=int, default=0, help='Worker processes for generation: 0=auto, 1=sequential')
    args = parser.parse_args()
    if args.workers < 0:
        parser.error('--workers must be non-negative')
    if args.mode == 'view':
        from .simulation.visualization import view
        view(args.output, args.device, args.config)
    else:
        cfg = json.loads(args.config.read_text(encoding='utf-8'))
        if args.save_raw:
            cfg['simulation']['save_raw_adc'] = True
        generate(cfg, args.output, args.workers)


if __name__ == '__main__':
    multiprocessing.freeze_support()
    main()
