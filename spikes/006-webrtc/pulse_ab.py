"""Compare CBR and LAN CQP using receiver-clock command-to-canvas latency."""
from pathlib import Path
import subprocess,sys,os,time,json,math,shutil
p=Path(__file__).resolve().parent;out=p/f'pulse-ab-{int(time.time())}';out.mkdir();print(out,flush=True)
for i,mode in enumerate(['cbr','cqp','cqp','cbr']):
    env={k:v for k,v in os.environ.items() if not k.startswith('S32_')};env.update(S32_PEER='ai9h365-880m',S32_VIEW_PREFLIGHT='1');
    if mode=='cqp':env['S32_GAME_CQP']='1'
    start=time.time();subprocess.run([sys.executable,str(p/'immediate_run.py')],env=env,timeout=180,check=True)
    for f in [p/'immediate-result.json',p/'probe-encoder.log']:
        assert f.stat().st_mtime>=start;shutil.copyfile(f,out/f'{i}-{mode}-{f.name}')
    d=json.loads((p/'immediate-result.json').read_text());rx=d['rx'];assert rx['ended']=='eof' and not rx['err'] and rx['dims']==[1920,1080];a=sorted(x['ms'] for x in rx['pulses'] if 'ms' in x);print(mode,len(a),len(rx['pulses']),[round(a[math.ceil(q*len(a))-1],2) for q in [.5,.95]],flush=True)
