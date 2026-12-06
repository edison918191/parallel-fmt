#!/usr/bin/env python3
"""Plot external-v1 measurements; missing/invalid data never become zero bars."""
import argparse
import collections
import csv
import json
import os
import pathlib
import tempfile
from run_final_eval import read_csv,write_csv


def plot(out):
    os.environ.setdefault('MPLCONFIGDIR',str(pathlib.Path(tempfile.gettempdir())/'fmt-mpl-external'))
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    meta=json.loads((out/'metadata.json').read_text());rows=read_csv(out/'summary.csv');checks=read_csv(out/'correctness.csv');diags=read_csv(out/'diagnostics.csv')
    record_checks=read_csv(out/'record_boundary_checks/correctness.csv')+read_csv(out/'record_boundary_checks_block1/correctness.csv')
    for r in record_checks:
        extra={k:'' for k in checks[0]} if checks else {}
        extra.update(workload='smallrecord_'+r['fixture'],variant='GP-'+r['mode']+'-block'+r['block'],status=r['status'],first_difference=r['first_difference'])
        checks.append(extra)
    target=out/'plots';target.mkdir(exist_ok=True);captions=[]
    order=['G','GP-pipe-default','GP-pipepart-default','GP-pipe-tuned','GP-pipepart-tuned','O','S','F','A']
    colors=dict(zip(order,['black','#1f77b4','#ff7f0e','#2ca02c','#d62728','#7f7f7f','#bcbd22','#9467bd','#8c564b']))
    def save(fig,name,source,condition):
        fig.tight_layout();fig.savefig(target/(name+'.png'),dpi=240);fig.savefig(target/(name+'.pdf'));fig.savefig(target/(name+'.svg'));plt.close(fig)
        write_csv(target/(name+'_data.csv'),source)
        captions.append(f'## {name}\n\n{meta["label"]}; width80; LC_ALL=C; {condition}. Where shown, elapsed-time error bars=IQR; n=samples in source table. Ratios are ratios of medians, not confidence intervals. Source: {name}_data.csv, derived from summary.csv/diagnostics.csv/correctness.csv and record_boundary_checks/correctness.csv when present. Actual bytes, seed and hashes: input_manifest.json. Empty cells mean unavailable/invalid, never zero runtime. GP W=job limit; our W=worker threads plus main; GP pipepart reads the regular file directly.\n')
    for section in ('overall','heldout'):
        selected=[r for r in rows if r['experiment']==section]
        if not selected:continue
        works=list(dict.fromkeys(r['workload'] for r in selected));fig,axes=plt.subplots(2,2,figsize=(14,9),squeeze=False)
        for ax,work in zip(axes.flat,works):
            rr=[r for r in selected if r['workload']==work];series=[v for v in order if any(r['variant']==v for r in rr)]
            for v in series:
                rs=sorted([r for r in rr if r['variant']==v],key=lambda r:int(r['workers']))
                if v=='G':ax.axhline(float(rs[0]['median_s']),color='black',linestyle='--',label='GNU fmt')
                else:
                    x=[int(r['workers']) for r in rs];y=[float(r['median_s']) for r in rs]
                    ax.errorbar(x,y,yerr=[[float(r['median_s'])-float(r['q25_s']) for r in rs],[float(r['q75_s'])-float(r['median_s']) for r in rs]],marker='o',label=v,color=colors[v],capsize=2)
            ax.set(title=work,xlabel='Workers / job limit',ylabel='Elapsed seconds');ax.set_xticks(sorted({int(r['workers']) for r in rr if r['variant']!='G'}));ax.legend(fontsize=7)
        save(fig,section+'_comparison',selected,'seed42 for overall; seed43 for heldout; Q=2W; default GP block1M; tuned block in gp_tuning.json')
        if section=='overall':
            for field in ('speedup_vs_gnu','relative_speedup','efficiency'):
                fig,axes=plt.subplots(2,2,figsize=(14,9),squeeze=False)
                for ax,work in zip(axes.flat,works):
                    rr=[r for r in selected if r['workload']==work and r['variant']!='G' and r[field]!='']
                    for v in (v for v in order if any(r['variant']==v for r in rr)):
                        rs=sorted([r for r in rr if r['variant']==v],key=lambda r:int(r['workers']))
                        ax.plot([int(r['workers']) for r in rs],[float(r[field]) for r in rs],marker='o',label=v,color=colors[v])
                    ax.set(title=work,xlabel='Workers / job limit',ylabel=field);ax.set_xticks(sorted({int(r['workers']) for r in rr}));ax.legend(fontsize=7)
                save(fig,'scaling_'+field,selected,'seed42; Q=2W; own W1 reference required for relative speedup/efficiency; ratios of medians')
    part_experiment='partition_matched' if any(r['experiment']=='partition_matched' for r in rows) else 'partition'
    partition=[r for r in rows if r['experiment']==part_experiment]
    if partition:
        fig,axes=plt.subplots(2,2,figsize=(16,10));labels=[];panels=[[],[],[],[]];lower=[];upper=[]
        dmap={r['config_hash']:r for r in diags}
        for r in partition:
            variants=('F','A','GP-pipe-default','GP-pipepart-default','GP-pipe-tuned','GP-pipepart-tuned') if part_experiment=='partition_matched' else ('F','A','GP-pipe-default','GP-pipepart-default')
            if r['variant']!='G' and (int(r['workers'])!=8 or r['variant'] not in variants):continue
            d=dmap.get(r['config_hash'],{});labels.append(r['workload']+'\n'+r['variant'])
            panels[0].append(float(r['median_s']));panels[1].append(float(d.get('gp_jobs') or d.get('batches') or 'nan'))
            lower.append(float(r['median_s'])-float(r['q25_s']));upper.append(float(r['q75_s'])-float(r['median_s']))
            panels[2].append(float(d.get('observed_max_concurrency') or d.get('executors_assigned') or d.get('workers_assigned') or 'nan'));panels[3].append(float(r['cpu_cores_mean'] or 'nan'))
        for i,(ax,values,title) in enumerate(zip(axes.flat,panels,['Elapsed seconds','External jobs / internal batches (distinct units)','GP job overlap / formatting executors (may include main)','Measured CPU cores mean (GP omitted)'])):
            ax.bar(range(len(labels)),values,yerr=[lower,upper] if i==0 else None,capsize=2);ax.set_xticks(range(len(labels)));ax.set_xticklabels(labels,rotation=80,fontsize=7);ax.set_title(title)
        source=[]
        for r in partition:
            d=dmap.get(r['config_hash'],{})
            source.append(dict(r,**{k:d.get(k,'') for k in ('parser_tasks','batches','workers_assigned','executors_assigned','worker_threads','gp_jobs','observed_max_concurrency','record_warnings')}))
        phase='post-pilot G/GP default+tuned/F/A interleaved phase' if part_experiment=='partition_matched' else 'initial default-only phase; later tuned GP rows are not plotted'
        save(fig,'partitioning',source,f'{phase}; experiment={part_experiment}; seed43; G is serial, others W8/Q16 where applicable; {meta["args"]["aux_size_mib"]}MiB canonical-word target; count and CPU panels are separate; diagnostics.csv is from separate runs')
    if checks:
        works=list(dict.fromkeys(r['workload'] for r in checks));variants=list(dict.fromkeys(r['variant'] for r in checks));status={'MATCH':0,'INVALID':1,'BLOCKED':2}
        matrix=[]
        for work in works:
            line=[]
            for variant in variants:
                cells=[status[r['status']] for r in checks if r['workload']==work and r['variant']==variant];line.append(max(cells) if cells else float('nan'))
            matrix.append(line)
        fig,ax=plt.subplots(figsize=(max(9,len(variants)*1.1),max(5,len(works)*.3)))
        image=ax.imshow(matrix,vmin=0,vmax=2,aspect='auto',cmap=matplotlib.colors.ListedColormap(['#4daf4a','#e41a1c','#999999']))
        ax.set_xticks(range(len(variants)));ax.set_xticklabels(variants,rotation=55,ha='right');ax.set_yticks(range(len(works)));ax.set_yticklabels(works,fontsize=7)
        fig.colorbar(image,ax=ax,ticks=[0,1,2]).ax.set_yticklabels(['MATCH','INVALID','BLOCKED'])
        save(fig,'correctness_matrix',checks,'worst status across worker/block settings per cell; supported default mode only')
    pilot=[r for r in rows if r['experiment']=='pilot' and r['variant'].startswith('GP')]
    if pilot:
        fig,axes=plt.subplots(1,2,figsize=(14,5))
        for ax,mode in zip(axes,('pipe','pipepart')):
            rr=[r for r in pilot if r['variant']=='GP-'+mode+'-pilot']
            for work,w in sorted(set((r['workload'],r['workers']) for r in rr)):
                rs=sorted([r for r in rr if r['workload']==work and r['workers']==w],key=lambda r:['64K','256K','1M','4M'].index(r['block']))
                ax.plot([r['block'] for r in rs],[float(r['median_s']) for r in rs],marker='o',label=work+'/W'+w)
            ax.set(title=mode,xlabel='Pilot block',ylabel='Median elapsed seconds');ax.legend(fontsize=7)
        save(fig,'block_sensitivity',pilot,'seed42 pilot; W4/8; pilot repeat count in source; selection frozen before seed43')
    (target/'figure_captions.md').write_text('# External baseline figures\n\n'+'\n'.join(captions))
    return target

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('directory',type=pathlib.Path);a=p.parse_args();print(plot(a.directory.resolve()))
