"""AI9 motion ABBA: each run keeps its own raw result and encoder log."""
import json, os, sys, time, subprocess as s, shutil, re, math
from pathlib import Path
p=Path(__file__).resolve().parent
out=p/('depth-ab-'+str(int(time.time())));out.mkdir();print(out,flush=True)
preset='--preset' in sys.argv or '--cqp' in sys.argv
for i,depth in enumerate([4,4,4,4] if preset else [4,1,1,4]):
    env=dict(os.environ,S32_PEER='ai9h365-880m',S32_VIEW_PREFLIGHT='1',S32_MOTION='1',S32_ASYNC_DEPTH=str(depth));env.pop('S32_HALF_REFRESH',None)
    env.pop('S32_FAST_AVC',None)
    if ('--cqp' in sys.argv or preset) and i in (1,2):env['S32_GAME_CQP' if '--cqp' in sys.argv else 'S32_FAST_AVC']='1'
    start=time.time();s.run([sys.executable,str(p/'immediate_run.py')],env=env,check=True,timeout=220)
    for name in ['motion-result.json','motion-encoder.log']:
        f=p/name;assert f.stat().st_mtime>=start;shutil.copyfile(f,out/f'{i}-{depth}-{name}')
    d=json.loads((p/'motion-result.json').read_text());rx=d['rx'];assert rx['ended']=='eof' and not rx['err'] and rx['frames']>0 and rx['dims']==[1920,1080],rx.get('err');log=(p/'motion-encoder.log').read_text();assert f'async={depth},' in log
    src={round(int(pts)*100/9):float(tm) for pts,tm in re.findall(r'^frame (\d+) ([\d.]+)',log,re.M)};acc=[];prev=None
    for k,t,pts in rx['trace']:
        if k=='draw' and pts in src and src[pts]!=prev: acc.append(t);prev=src[pts]
    gaps=sorted(b-a for a,b in zip(acc,acc[1:]));print(i,depth,rx['frames'],len(acc),[round(gaps[math.ceil(q*len(gaps))-1],2) for q in [.5,.95,.99]],re.search(r'acquired_to_bitstream[^\n]+',log)[0],flush=True)
