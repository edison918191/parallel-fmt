#!/usr/bin/env python3
"""Publication/export figures for the final evaluation (PNG 240 dpi, SVG, PDF)."""
import argparse
import collections
import csv
import hashlib
import json
import math
import os
import pathlib
import statistics
import tempfile

ROOT=pathlib.Path(__file__).resolve().parents[1]
COLORS={'G':'#777777','GP':'#56B4E9','O':'#222222','S':'#0072B2','F':'#E69F00','Z':'#CC79A7','Q':'#009E73','A':'#D55E00'}
LABELS={'G':'GNU fmt','GP':'GNU Parallel + fmt','O':'Original Pthreads','S':'Latest single','F':'Fixed K32','Z':'Size K32 / 16 KiB','Q':'Queue K16 (max32)','A':'Adaptive K32 / 16 KiB'}
KINDS=['short','uniform','mixed','skewed']


def read(path):
    if not path.exists():return []
    with path.open(newline='') as f:return list(csv.DictReader(f))


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('directory',type=pathlib.Path)
    p.add_argument('--output',type=pathlib.Path,help='default plots/; use a new directory for alternate renders')
    p.add_argument('--workers',type=int,default=4,help='headline bar-chart worker count')
    a=p.parse_args();run=a.directory.resolve();out=a.output or run/'plots';out.mkdir(parents=True,exist_ok=True)
    os.environ.setdefault('MPLCONFIGDIR',str(pathlib.Path(tempfile.gettempdir())/('fmt-mpl-'+str(os.getuid()))))
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    import numpy as np
    plt.rcParams.update({'font.size':11,'axes.titlesize':13,'axes.labelsize':11,'legend.fontsize':9,'savefig.facecolor':'white','pdf.fonttype':42})
    rows=read(run/'summary.csv');correct=read(run/'correctness.csv');diags=read(run/'diagnostics.csv')
    meta=json.loads((run/'metadata.json').read_text());inputs=json.loads((run/'input_manifest.json').read_text())
    if not rows:raise RuntimeError('No completed valid measurements to plot')
    valid={r['config_hash'] for r in correct if r['status']=='MATCH'}
    if any(r['config_hash'] not in valid for r in rows):raise RuntimeError('Invalid result in summary')
    captions=[]
    def find(experiment,workload,variant,w,queue=None):
        selected=[r for r in rows if r['experiment']==experiment and r['workload']==workload and r['variant']==variant and int(r['workers'])==w and (queue is None or int(r['queue'])==queue)]
        if len(selected)>1:raise RuntimeError('Ambiguous plotting condition')
        return selected[0] if selected else None
    def diag(experiment,workload,variant,w,queue=None):
        return [r for r in diags if r['experiment']==experiment and r['workload']==workload and r['variant']==variant and int(r['workers'])==w and (queue is None or int(r['queue'])==queue)]
    def save(fig,name,title,caption,handles=None):
        fig.suptitle(title,fontsize=15,y=.99)
        if handles:
            fig.legend(list(handles.values()),list(handles),loc='lower center',bbox_to_anchor=(.5,.035),ncol=min(4,len(handles)),frameon=False)
        fig.text(.5,.008,caption,ha='center',fontsize=8,wrap=True)
        fig.tight_layout(rect=(0,.12 if handles else .065,1,.94))
        for ext in ('png','svg','pdf'):fig.savefig(out/(name+'.'+ext),dpi=240)
        plt.close(fig);captions.append(dict(figure=name,title=title,caption=caption))
    def bars(ax,condition,variants,scale=1):
        for i,v in enumerate(variants):
            r=condition(v)
            if r:
                y=float(r['median_elapsed_s'])*scale
                error=[[max(0,y-float(r['q25_elapsed_s'])*scale)],[max(0,float(r['q75_elapsed_s'])*scale-y)]]
                ax.bar(i,y,color=COLORS[v],yerr=error,capsize=3,width=.75)
                ax.text(i,y,'%0.3f'%y,ha='center',va='bottom',fontsize=8)
            else:
                ax.text(i,.06,'BLOCKED' if v=='GP' else 'NO DATA',transform=ax.get_xaxis_transform(),rotation=90,ha='center',color=COLORS.get(v,'gray'),fontsize=9)
        ax.set_xticks(range(len(variants)));ax.set_xticklabels(variants);ax.set_ylim(bottom=0);ax.grid(axis='y',alpha=.2)
    size=meta['settings']['size_mib'];aux=meta['settings']['aux_size_mib'];n=meta['settings']['repeats']
    fig,axes=plt.subplots(2,2,figsize=(12.5,8))
    for ax,kind in zip(axes.flat,KINDS):
        bars(ax,lambda v:find('overall','main_'+kind,v,1 if v=='G' else a.workers),['G','GP','O','S','F','A'])
        ax.set(title=kind,ylabel='Median elapsed (s)')
    caption=f'{size} MiB seed42; W={a.workers}, Q=2W (Pthreads); width80; n={n}, IQR. GNU MATCH only; GP blocker ≠ measured zero. Source: raw.csv / overall.'
    handles={LABELS[v]:plt.Rectangle((0,0),1,1,color=COLORS[v]) for v in ('G','GP','O','S','F','A')}
    save(fig,'overall_optimization','Whole-system baselines and batching progression',caption,handles)

    for field,name,title,ylabel in [('speedup_vs_gnu','scalability_speedup','Absolute speedup vs GNU fmt','GNU median / variant median'),
                                    ('relative_speedup','scalability_relative','Relative scaling within each implementation','Own W1 median / WN median'),
                                    ('worker_efficiency','scalability_efficiency','Worker-normalized efficiency','Relative speedup / W (main excluded)')]:
        fig,axes=plt.subplots(2,2,figsize=(12.5,8));handles={}
        for ax,kind in zip(axes.flat,KINDS):
            for v in ('O','S','F','A'):
                points=sorted([r for r in rows if r['experiment']=='overall' and r['workload']=='main_'+kind and r['variant']==v and r.get(field)],key=lambda r:int(r['workers']))
                if not points:continue
                line,=ax.plot([int(r['workers']) for r in points],[float(r[field]) for r in points],'-o',color=COLORS[v],label=LABELS[v],markersize=5);handles[LABELS[v]]=line
            ws=sorted({int(r['workers']) for r in rows if r['experiment']=='overall' and r['variant']=='F'})
            ax.set_xticks(ws);ax.set(title=kind,xlabel='Worker threads W (+1 main)',ylabel=ylabel);ax.grid(alpha=.2);ax.set_ylim(bottom=0)
            ax.axhline(1,color='#888888',ls='--',lw=1)
            if ws and max(ws)>=12:
                ax.axvline(12,color='#aaaaaa',ls=':',lw=1);ax.axvspan(12,max(ws)+.3,color='gray',alpha=.07)
        save(fig,name,title,f'{size} MiB seed42; Q=2W; width80; n={n}; GNU MATCH only. Shaded >12 logical CPUs; W16 implies 17 total threads. Source: raw.csv / overall.',handles)

    for memory in (False,True):
        fig,axes=plt.subplots(2,2,figsize=(12.5,8));handles={}
        for ax,kind in zip(axes.flat,KINDS):
            for i,v in enumerate(('S','F','Z','Q','A')):
                positions=[];values=[];low=[];high=[]
                for j,w in enumerate((4,8)):
                    r=find('policy','aux_'+kind,v,w,32)
                    if not r:continue
                    x=j+(i-2)*.15;positions.append(x)
                    value=float(r['median_peak_rss_kib'])/1024 if memory else float(r['median_elapsed_s'])*1000
                    values.append(value)
                    low.append(0 if memory else max(0,value-float(r['q25_elapsed_s'])*1000))
                    high.append(0 if memory else max(0,float(r['q75_elapsed_s'])*1000-value))
                if values:
                    container=ax.bar(positions,values,width=.14,color=COLORS[v],yerr=None if memory else [low,high],capsize=2,label=LABELS[v]);handles[LABELS[v]]=container
            ax.set_xticks([0,1]);ax.set_xticklabels(['W4','W8']);ax.set(title=kind,ylabel='Process peak RSS (MiB)' if memory else 'Median elapsed (ms)');ax.grid(axis='y',alpha=.2);ax.set_ylim(bottom=0)
        save(fig,'batching_rss' if memory else 'batching_ablation','Matched-hard-cap policy contrasts'+(' — memory' if memory else ''),
             f'{aux} MiB seed43; W4/8, Q32; width80; n={n}. F/Z/A max32; Q base16 max32; S=1. GNU MATCH only. Source: raw.csv / policy.',handles)

    for metric,name,label in [('median_elapsed_s','queue_capacity_tradeoff','Median elapsed (ms)'),('median_peak_rss_kib','queue_capacity_rss','Process peak RSS (MiB)')]:
        fig,axes=plt.subplots(1,3,figsize=(14,4.8));handles={}
        for ax,kind in zip(axes,('short','mixed','skewed')):
            for v in ('F','A'):
                points=sorted([r for r in rows if r['experiment']=='capacity' and r['workload']=='aux_'+kind and r['variant']==v],key=lambda r:int(r['queue']))
                if not points:continue
                scale=1000 if metric=='median_elapsed_s' else 1/1024
                x=[int(r['queue']) for r in points];y=[float(r[metric])*scale for r in points]
                line,=ax.plot(x,y,'-o',color=COLORS[v],label=LABELS[v]);handles[LABELS[v]]=line
                if metric=='median_elapsed_s':ax.fill_between(x,[float(r['q25_elapsed_s'])*scale for r in points],[float(r['q75_elapsed_s'])*scale for r in points],color=COLORS[v],alpha=.15)
            ax.set_xscale('log',base=2);ax.set_xticks([4,8,16,32,64]);ax.set_xticklabels(['4','8','16','32','64']);ax.set(title=kind,xlabel='Outstanding batch capacity Q',ylabel=label);ax.set_ylim(bottom=0);ax.grid(alpha=.2)
        save(fig,name,'Capacity effect (fixed) and capacity × feedback interaction (adaptive)',f'{aux} MiB seed43; W4; Q4/8/16/32/64; K32, base16KiB; width80; n={n}. GNU MATCH only. Source: raw.csv / capacity.',handles)

    fig,axes=plt.subplots(1,3,figsize=(14,4.8));handles={}
    for ax,kind in zip(axes,('short','mixed','skewed')):
        for v in ('F','A'):
            x=[];y=[]
            for q in (4,8,16,32,64):
                points=diag('capacity','aux_'+kind,v,4,q)
                if points:x.append(q);y.append(statistics.median(float(r['hol_wait_ns']) for r in points)/1e6)
            if y:
                line,=ax.plot(x,y,'-o',color=COLORS[v],label=LABELS[v]);handles[LABELS[v]]=line
        ax.set_xscale('log',base=2);ax.set_xticks([4,8,16,32,64]);ax.set_xticklabels(['4','8','16','32','64']);ax.set(title=kind,xlabel='Outstanding batches Q',ylabel='Observed HOL wait (ms)');ax.grid(alpha=.2);ax.set_ylim(bottom=0)
    save(fig,'hol_wait','Observed ordered-output waits',f'{aux} MiB seed43; W4,Q sweep,K32,base16KiB,width80; {meta["settings"]["diagnostic_repeats"]} separate stats-on probes. Not formal throughput. Source: diagnostics.csv / capacity.',handles)

    fig,ax=plt.subplots(figsize=(15,5));ax.axis('off');table_rows=[]
    for work in ('indent','blank_control','continuous'):
        r=find('partition',work,'F',8);g=find('partition',work,'G',1);probes=diag('partition',work,'F',8)
        if not r:continue
        batches=statistics.median(float(x['submitted']) for x in probes) if probes else float('nan')
        assigned=statistics.median(float(x['workers_with_tasks']) for x in probes) if probes else float('nan')
        table_rows.append([work,str(inputs[work]['parser_tasks']),str(int(batches)) if probes else 'NA',str(int(assigned)) if probes else 'NA',
                           '%.2f'%float(r['process_cpu_cores_mean']),'MATCH','BLOCKED' if not meta['tools']['parallel']['path'] else 'see joblogs',
                           '%.3f'%float(r['median_elapsed_s']),'%.3f'%float(g['median_elapsed_s']) if g else 'NA'])
    if table_rows:
        table=ax.table(cellText=table_rows,colLabels=['Input structure','Parser\ntasks','F scheduled\nbatches','Workers given\n≥1 task*','Process CPU\ncores mean**','GNU\ncheck','GP jobs /\nconcurrency','F W8\nseconds','GNU\nseconds'],loc='center',cellLoc='center',colWidths=[.16,.08,.1,.11,.1,.08,.12,.08,.08])
        table.auto_set_font_size(False);table.set_fontsize(10);table.scale(1,3)
    caption=f'{aux} MiB approx, identical canonical words; W8,Q16,F K32,width80,n={n}. *Assignment ≠ simultaneous utilization; **(user+sys)/wall includes main. GNU MATCH. Source: input_manifest.json, raw.csv / partition, diagnostics.csv.'
    save(fig,'partitioning_correctness','Task decomposition responds to indentation, not only blank records',caption)

    # Same-binary Phase 2 scheduling contrast, imported without relabeling its campaign.
    historical=ROOT/'benchmarks/phase2/20261204_01/static_comparison'
    hm=json.loads((historical/'metadata.json').read_text())
    latest_hash=meta['binary_hashes']['build/latest/parallel_fmt']
    reused_checks=read(run/'reused_static_correctness.csv')
    if hm['binary_sha256']==latest_hash and len(reused_checks)==32 and all(r['status']=='MATCH' for r in reused_checks):
        hr=read(historical/'summary.csv');hd=read(historical/'diagnostic_runs.csv');hw=read(historical/'workers.csv')
        fig,axes=plt.subplots(1,2,figsize=(13,5.2));handles={}
        for scheduler,color,offset in [('dynamic',COLORS['F'],-.18),('static','#9A6C00',.18)]:
            times=[];low=[];high=[];imbalance=[]
            for kind in KINDS:
                r=next(r for r in hr if r['workload']==kind and r['scheduler']==scheduler and r['mode']=='fixed' and r['workers']=='4')
                val=float(r['median_elapsed_s'])*1000;times.append(val);low.append(val-float(r['q25_elapsed_s'])*1000);high.append(float(r['q75_elapsed_s'])*1000-val)
                ds=[float(r['format_imbalance_max_over_mean']) for r in hd if r['workload']==kind and r['scheduler']==scheduler and r['mode']=='fixed' and r['workers']=='4']
                imbalance.append(statistics.median(ds))
            x=np.arange(4)+offset
            bar=axes[0].bar(x,times,width=.34,color=color,yerr=[low,high],capsize=3,label=scheduler);handles[scheduler]=bar
            axes[1].bar(x,imbalance,width=.34,color=color,label=scheduler)
        axes[0].set_ylabel('Median elapsed (ms)');axes[1].set_ylabel('Format wall max / mean across workers');axes[1].axhline(1,color='gray',ls='--',lw=1)
        for ax in axes:ax.set_xticks(range(4));ax.set_xticklabels(KINDS);ax.grid(axis='y',alpha=.2);ax.set_ylim(bottom=0)
        save(fig,'scheduling_load_balance','This static cyclic implementation loses balance and adds scheduling cost',
             'REUSED same-binary Phase2: 16MiB seed43,file input,W4,Q32,Fixed32,width80,n10 + 3 probes. GNU equivalence newly checked on matching aux input. Source: benchmarks/phase2/20261204_01/static_comparison/summary.csv + diagnostic_runs.csv.',handles)
        (out/'scheduling_lineage.json').write_text(json.dumps(dict(source=str(historical),binary_sha256=latest_hash,scope='reused exact binary; file input; not merged into new stdin timing'),indent=2)+'\n')
        fig,axes=plt.subplots(2,2,figsize=(12.5,8));handles={}
        for ax,kind in zip(axes.flat,KINDS):
            for scheduler,color in [('dynamic',COLORS['F']),('static','#9A6C00')]:
                vals=[]
                for worker in range(4):
                    samples=[float(r['worker_format_ns'])/1e6 for r in hw if r['workload']==kind and r['scheduler']==scheduler and r['mode']=='fixed' and r['workers']=='4' and int(r['id'])==worker]
                    vals.append(statistics.median(samples))
                line,=ax.plot(range(4),vals,'o',color=color,label=scheduler,linestyle='-' if scheduler=='dynamic' else '--');handles[scheduler]=line
            ax.set_xticks(range(4));ax.set(title=kind,xlabel='Worker ID',ylabel='Format wall time (ms)');ax.grid(alpha=.2)
        save(fig,'worker_busy_backup','Per-worker format wall time (overlapping threads)',
             'REUSED exact binary: benchmarks/phase2/20261204_01/static_comparison/workers.csv,16MiB seed43,file input,W4,Q32,Fixed32,width80,3 probes. Wall times are not CPU time and must not be stacked.',handles)

    fields=[('spool_ns','spool'),('parse_ns','parse'),('input_read_ns','staging'),('batch_select_ns','select'),('submit_ns','submit'),('writer_wait_ns','wait'),('writer_write_ns','write'),('writer_retire_ns','retire'),('flush_ns','flush')]
    fig,axes=plt.subplots(2,2,figsize=(14,9));handles={}
    for ax,kind in zip(axes.flat,KINDS):
        for offset,v in [(-.18,'F'),(.18,'A')]:
            points=diag('policy','aux_'+kind,v,4,32)
            if not points:continue
            values=[statistics.median(float(r[field])/float(r['elapsed_ns'])*100 for r in points) for field,_ in fields]
            b=ax.bar(np.arange(len(fields))+offset,values,width=.34,color=COLORS[v],label=LABELS[v]);handles[LABELS[v]]=b
        ax.set_xticks(range(len(fields)));ax.set_xticklabels([name for _,name in fields],rotation=35,ha='right');ax.set(title=kind,ylabel='Main API wall / observed elapsed (%)');ax.grid(axis='y',alpha=.2)
    save(fig,'pipeline_diagnostics','Main-thread time scopes (worker time deliberately separate)',
         f'{aux} MiB seed43; stdin,W4,Q32,K32,base16KiB,width80; {meta["settings"]["diagnostic_repeats"]} stats-on probes. Wait API includes lock/reacquire, not pure contention. Source: diagnostics.csv / policy.',handles)

    (out/'figure_captions.md').write_text('# Figure captions\n\nNew CSV paths are relative to the parent campaign directory; historical paths prefixed benchmarks/ are relative to the repository root.\n\n'+'\n\n'.join('## '+r['figure']+'\n\n'+r['caption'] for r in captions)+'\n')
    (out/'figures.json').write_text(json.dumps(captions,indent=2)+'\n')
    print('Figures:',out,'('+str(len(captions))+' plots × PNG/SVG/PDF)',flush=True)


if __name__=='__main__':main()
