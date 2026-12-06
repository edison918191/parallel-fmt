#!/usr/bin/env python3
"""Compare frozen candidates against GNU bytes and a matched local baseline."""
import argparse,csv,hashlib,json,os,pathlib,random,statistics,subprocess,time,shutil,shlex
from run_batching import generate
from run_final_eval import quantile
ROOT=pathlib.Path(__file__).resolve().parents[1]
ENV=dict(os.environ,LC_ALL='C')
def sha(p):
 h=hashlib.sha256()
 with p.open('rb') as f:
  for b in iter(lambda:f.read(1024**2),b''):h.update(b)
 return h.hexdigest()
def main():
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('--config',type=pathlib.Path,required=True);p.add_argument('--output',type=pathlib.Path,required=True);p.add_argument('--inputs',type=pathlib.Path,required=True);p.add_argument('--size-mib',type=int,default=16);p.add_argument('--seed',type=int,default=42);p.add_argument('--repeats',type=int,default=7);p.add_argument('--workers',type=int,nargs='+',default=[4,8]);p.add_argument('--modes',nargs='+',default=['fixed','adaptive']);p.add_argument('--batch-size',type=int,default=32);p.add_argument('--workloads',nargs='+',choices=['short','uniform','mixed','skewed','continuous'],default=['short','uniform','mixed','skewed'])
 a=p.parse_args()
 if min(a.size_mib,a.repeats,a.batch_size,*a.workers)<1:p.error('positive sizes/repeats/workers required')
 gnu=str(pathlib.Path(shutil.which('fmt')).resolve())
 variants=json.loads(a.config.read_text());out=a.output.resolve();out.mkdir(parents=True,exist_ok=False);(out/'logs').mkdir();shutil.copy2(__file__,out/'runner.py');a.inputs=a.inputs.resolve();a.inputs.mkdir(parents=True,exist_ok=True)
 manifest={};allrows=[];correct=[]
 for v in variants:
  v['binary']=str(pathlib.Path(v['binary']).resolve());v['sha256']=sha(pathlib.Path(v['binary']))
  parent=pathlib.Path(v['binary']).parent
  v['sources']={f.name:sha(f) for f in [*parent.glob('*.c'),*parent.glob('*.h')]}
  if (parent/'build.json').exists():v['build']=json.loads((parent/'build.json').read_text())
 (out/'metadata.json').write_text(json.dumps({'variants':variants,'args':{k:str(v) if isinstance(v,pathlib.Path) else v for k,v in vars(a).items()},'runner_sha256':sha(pathlib.Path(__file__)), 'gnu':{'path':gnu,'sha256':sha(pathlib.Path(gnu)),'version':subprocess.check_output([gnu,'--version'],text=True).splitlines()[0]}, 'locale':'C','delivery':'seekable stdin, stdout=/dev/null; separate byte checks + warmup'},indent=2)+'\n')
 for kind in a.workloads:
  src=a.inputs/('%s_%d_%d.txt'%(kind,a.seed,a.size_mib))
  if not src.exists():
   if kind=='continuous':
    rng=random.Random(a.seed)
    with src.open('wb') as f:
     while f.tell()<a.size_mib*1024**2:f.write((' '.join(rng.choices('parallel systems workers scheduler memory output'.split(),k=256))+'\n').encode())
   else:generate(src,kind,a.size_mib*1024**2,seed=a.seed)
  manifest[kind]={'bytes':src.stat().st_size,'sha256':sha(src)}
  ref=out/(kind+'.reference')
  with src.open('rb') as f,ref.open('wb') as dst:subprocess.run([gnu,'-w','80'],stdin=f,stdout=dst,env=ENV,check=True)
  expected=sha(ref);configs=[]
  for v in variants:
   kind_v=v.get('kind','pthread')
   dims=[(1,'reference')] if kind_v=='gnu' else [(w,'reference') for w in a.workers] if kind_v.startswith('gp') else [(w,m) for w in a.workers for m in a.modes]
   for w,mode in dims:
     if kind_v=='gnu':
      if str(pathlib.Path(v['binary']).resolve())!=gnu:raise RuntimeError('GNU reference must be the same frozen fmt')
      cmd=[gnu,'-w','80']
     elif kind_v.startswith('gp'):
      if 'GNU parallel' not in subprocess.check_output([v['binary'],'--version'],text=True):raise RuntimeError('not GNU Parallel')
      cmd=[v['binary'],'--will-cite','--pipepart','-a',str(src),'-k','-j',str(w),'--recend','\n\n','--block',v.get('block','4M'),shlex.quote(gnu)+' -w 80']
     else:
      cmd=[v['binary'],'-w','80','-j',str(w),'--batch',mode,'--batch-size',str(a.batch_size),'--queue-size',str(2*w),*v.get('extra',[])]
     tag='%s_%s_%d_%s'%(kind,v['name'],w,mode);actual=out/'actual'
     with src.open('rb') as f,actual.open('wb') as dst:r=subprocess.run(cmd,stdin=f,stdout=dst,stderr=subprocess.PIPE,env=ENV,timeout=120)
     with (out/'commands.jsonl').open('a') as log:log.write(json.dumps(dict(phase='correctness',argv=cmd,workload=kind,variant=v['name'],workers=w,mode=mode,exit=r.returncode))+'\n')
     match=r.returncode==0 and sha(actual)==expected
     correct.append(dict(workload=kind,variant=v['name'],workers=w,mode=mode,status='MATCH' if match else 'INVALID',exit=r.returncode))
     (out/'logs'/(tag+'_correctness.log')).write_bytes(r.stderr)
     with (out/'correctness.csv').open('a',newline='') as f:
      wr=csv.DictWriter(f,fieldnames=list(correct[-1]))
      if len(correct)==1:wr.writeheader()
      wr.writerow(correct[-1])
     if not match:raise RuntimeError('INVALID '+tag)
     configs.append((v,w,mode,cmd,tag))
  with open(os.devnull,'wb') as sink:
   for v,w,mode,cmd,tag in configs:
    with src.open('rb') as f:subprocess.run(cmd,stdin=f,stdout=sink,env=ENV,check=True,timeout=120)
   rng=random.Random(a.seed)
   for repeat in range(a.repeats):
    order=list(configs);rng.shuffle(order)
    for v,w,mode,cmd,tag in order:
     timing=out/'logs'/(tag+'_time')
     with (out/'commands.jsonl').open('a') as log:log.write(json.dumps(dict(phase='timing',argv=cmd,workload=kind,variant=v['name'],workers=w,mode=mode,repeat=repeat))+'\n')
     start=time.perf_counter()
     with src.open('rb') as f:r=subprocess.run(['/usr/bin/time','-f','%U,%S,%M','-o',str(timing),*cmd],stdin=f,stdout=sink,stderr=subprocess.PIPE,env=ENV,timeout=120)
     elapsed=time.perf_counter()-start;(out/'logs'/(tag+'_%d.log'%repeat)).write_bytes(r.stderr)
     if r.returncode:raise RuntimeError('timed failure '+tag)
     user,system,rss=timing.read_text().strip().split(',')
     if v.get('kind','').startswith('gp'):user=system=rss=''
     row=dict(workload=kind,variant=v['name'],workers=w,mode=mode,repeat=repeat,bytes=src.stat().st_size,elapsed_s=elapsed,user_s=user,sys_s=system,rss_kib=rss)
     allrows.append(row)
     with (out/'raw.csv').open('a',newline='') as f:
      wr=csv.DictWriter(f,fieldnames=list(row))
      if len(allrows)==1:wr.writeheader()
      wr.writerow(row)
  actual.unlink();ref.unlink();print(kind,'complete',flush=True)
 summary=[]
 groups={}
 for row in allrows:groups.setdefault((row['variant'],row['workload'],row['workers'],row['mode']),[]).append(row)
 for (name,kind,w,mode),rs in groups.items():
  ts=[r['elapsed_s'] for r in rs]
  base=groups.get((variants[0]['name'],kind,w,mode),[])
  gnu_rows=[r['elapsed_s'] for r in allrows if r['workload']==kind and next(v for v in variants if v['name']==r['variant']).get('kind')=='gnu']
  summary.append(dict(workload=kind,variant=name,workers=w,mode=mode,n=len(ts),median_s=statistics.median(ts),q25_s=quantile(ts,.25),q75_s=quantile(ts,.75),speedup=statistics.median(r['elapsed_s'] for r in base)/statistics.median(ts) if base else '',speedup_vs_gnu=statistics.median(gnu_rows)/statistics.median(ts) if gnu_rows else '',rss_kib=statistics.median(int(r['rss_kib']) for r in rs) if rs[0]['rss_kib'] else ''))
 for name,rs in [('summary',summary),('correctness',correct)]:
  with (out/(name+'.csv')).open('w',newline='') as f:w=csv.DictWriter(f,fieldnames=list(rs[0]));w.writeheader();w.writerows(rs)
 (out/'inputs.json').write_text(json.dumps(manifest,indent=2)+'\n')
 for v in variants:assert sha(pathlib.Path(v['binary']))==v['sha256']
 assert sha(pathlib.Path(gnu))==json.loads((out/'metadata.json').read_text())['gnu']['sha256']
 print(out,flush=True)
if __name__=='__main__':main()
