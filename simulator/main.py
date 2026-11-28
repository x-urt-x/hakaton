import argparse
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
import numpy as np
from .simulation.registry import SENSORS
from .simulation.world import position, prepare_wind
from common.parser import decode

ROOT = Path(__file__).resolve().parent

def write_line(f, obj):
    f.write(json.dumps(obj, ensure_ascii=False, separators=(',',':'))+'\n')

def generate(cfg, output):
    s=cfg['simulation']
    interval_ms=int(s['interval_ms'])
    if not 0<interval_ms<=180000 or s['duration_s']*1000 % interval_ms:
        raise ValueError('duration_s must contain whole observation intervals (up to 180 seconds)')
    origin=datetime.fromisoformat(s['start_utc'].replace('Z','+00:00')).astimezone(timezone.utc)
    if origin.microsecond%1000:
        raise ValueError('start_utc must be aligned to milliseconds')
    prepare_wind(cfg)
    output.mkdir(parents=True,exist_ok=True)
    rng=np.random.default_rng(s['seed'])
    devices=[]
    raw_files={}
    raw_manifest={}
    for old in output.glob('raw_*.u16'):
        old.unlink()
    (output/'raw_manifest.json').unlink(missing_ok=True)
    try:
        for i,d in enumerate(cfg['devices']):
            generator, processor = SENSORS[d['sensor_type']]
            devices.append((d,generator(cfg,d,int(s['seed'])+i+1),processor(cfg)))
            if s.get('save_raw_adc',True) and d['sensor_type']=='acoustic':
                name=f'raw_{i}.u16'
                raw_files[i]=(output/name).open('wb')
                raw_manifest[d['id']]={'file':name,'sample_rate_hz':8000,'dtype':'<u2'}
        rows=[]
        with (output/'ground_truth.jsonl').open('w',encoding='utf-8') as truth:
            truth_step=float(s.get('truth_step_s',1.0))
            if truth_step<=0: raise ValueError('truth_step_s must be positive')
            times=list(np.arange(0,float(s['duration_s']),truth_step))+[float(s['duration_s'])]
            for t in times:
                write_line(truth, {'time_s':t,'devices':{d['id']:position(d,t).tolist() for d,_,_ in devices},'sources':{src['id']:position(src,t).tolist() for src in cfg.get('sources',[])}})
        for index in range(int(s['duration_s']*1000//interval_ms)):
            t=index*interval_ms/1000
            dt=origin+timedelta(seconds=t)
            start_ms=((dt.minute*60+dt.second)*1000+dt.microsecond//1000)
            for i,(d,g,p) in enumerate(devices):
                p.begin(interval_ms,start_ms)
                for block in g.blocks(index*interval_ms,interval_ms):
                    if i in raw_files: raw_files[i].write(block.astype('<u2',copy=False).tobytes())
                    p.feed(block)
                payload=p.finish()
                comm=cfg.get('communication',{})
                delay=float(rng.uniform(comm.get('delay_min_s',0),comm.get('delay_max_s',300)))
                received=dt+timedelta(milliseconds=interval_ms,seconds=delay)
                row={'device_id':d['id'],'sensor_type':d['sensor_type'],'message_date_utc':received.isoformat(),'observation_start_utc':dt.isoformat(),'interval_ms':interval_ms,'simulated_position_m':position(d,t+interval_ms/2000).tolist(),'payload_hex':payload.hex(),'decoded':decode(payload)}
                lost=rng.random()<comm.get('loss_probability',0)
                rows.append((received,lost,row))
            print(f'Window {index+1}: {len(devices)} packets generated',flush=True)
        rows.sort(key=lambda x:x[0])
        with (output/'packets.jsonl').open('w',encoding='utf-8') as packets, (output/'observations.jsonl').open('w',encoding='utf-8') as obs:
            for _,lost,row in rows:
                write_line(obs,{**row,'lost':bool(lost)})
                if not lost: write_line(packets,{k:v for k,v in row.items() if k not in ('decoded','observation_start_utc')})
        (output/'raw_manifest.json').write_text(json.dumps(raw_manifest,indent=2),encoding='utf-8')
        (output/'scenario.json').write_text(json.dumps(cfg, indent=2, ensure_ascii=False),encoding='utf-8')
        print(f'{len(rows)} observations; {sum(not x[1] for x in rows)} received; output: {output}')
    finally:
        for _,_,p in devices: p.close()
        for f in raw_files.values(): f.close()

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--config',type=Path,default=ROOT/'config.json')
    parser.add_argument('--output',type=Path,default=ROOT/'output')
    parser.add_argument('--mode',choices=['generate','view'],default='generate')
    parser.add_argument('--device',default=None)
    parser.add_argument('--save-raw',action='store_true',help='Save input ADC samples even if disabled in config')
    args=parser.parse_args()
    if args.mode=='view':
        from .simulation.visualization import view
        view(args.output,args.device,args.config)
    else:
        cfg=json.loads(args.config.read_text(encoding='utf-8'))
        if args.save_raw: cfg['simulation']['save_raw_adc']=True
        generate(cfg,args.output)

if __name__=='__main__': main()
