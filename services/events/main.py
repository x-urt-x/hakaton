"""Run historical observation diagnostics in batch or service mode."""
import argparse
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from time import sleep
from common.database import DEFAULT_CONFIG
from common.observation_reader import utc_arg, load_session_bounds
from .pipeline import ProcessingWindow, run_pipeline

DEFAULT_SETTINGS = Path(__file__).with_name('config.json')
DEFAULTS = dict(window_seconds=300, delivery_delay_seconds=300, step_seconds=60, poll_seconds=10)


def settings(path):
    with open(path, encoding='utf-8-sig') as file:
        data = json.load(file)
    if not isinstance(data, dict) or set(data)-set(DEFAULTS):
        raise ValueError('Invalid pipeline config keys')
    data = dict(DEFAULTS, **data)
    for key,value in data.items():
        if type(value) is not int or value < (0 if key == 'delivery_delay_seconds' else 1):
            raise ValueError(f'Invalid config value: {key}')
    return data


def latest_window(cfg):
    cutoff = datetime.now(timezone.utc).timestamp()-cfg['delivery_delay_seconds']
    step = cfg['step_seconds']
    end = datetime.fromtimestamp((int(cutoff)//step)*step, timezone.utc)
    return ProcessingWindow(end-timedelta(seconds=cfg['window_seconds']),end)


def session_window(args):
    start, end = load_session_bounds(args)
    if start is None or end is None or end <= start:
        raise ValueError(f'No timed acoustic observations: source={args.source} session_id={args.session_id}')
    return ProcessingWindow(start, end)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--source', required=True)
    p.add_argument('--session-id', required=True, type=int)
    p.add_argument('--mode', choices=('batch','service'), default='batch',
                   help='batch: entire session by default; service: rolling delayed window')
    p.add_argument('--view', action='store_true', help='Display diagnostics in a separate window')
    p.add_argument('--start', type=utc_arg)
    p.add_argument('--end', type=utc_arg)
    p.add_argument('--config', default=DEFAULT_CONFIG, help='Database .env')
    p.add_argument('--pipeline-config', default=DEFAULT_SETTINGS)
    p.add_argument('--review-file', type=Path, help='Optional manually authored JSON review records')
    p.add_argument('--checks-file', type=Path, help='Explicit sequential review assessments in JSON')
    args = p.parse_args()
    if not args.source.strip() or args.source != args.source.strip():
        p.error('Invalid source')
    if not -(2**63) <= args.session_id < 2**63:
        p.error('Invalid bigint session ID')
    if bool(args.start) != bool(args.end) or (args.start and args.start >= args.end):
        p.error('Specify both --start and --end, with start < end')
    if args.mode == 'service' and args.start:
        p.error('Explicit bounds are available only in batch mode')
    try:
        cfg = settings(args.pipeline_config)
    except (OSError,ValueError) as exc:
        p.error(str(exc))
    fixed = ProcessingWindow(args.start,args.end) if args.start else None
    if args.view:
        from .viewer import show
        show(args,cfg,fixed,latest_window,session_window)
    elif args.mode == 'batch':
        try:
            run_pipeline(args, fixed or session_window(args))
        except Exception as exc:
            p.exit(1, f'ERROR {exc}\n')
    else:
        previous = None
        try:
            while True:
                window = latest_window(cfg)
                if previous != window.end:
                    try:
                        run_pipeline(args,window)
                        previous = window.end
                    except Exception as exc:
                        print(f'ERROR {exc}',flush=True)
                sleep(cfg['poll_seconds'])
        except KeyboardInterrupt:
            print('STOP',flush=True)

if __name__ == '__main__':
    main()
