#!/usr/bin/env python3
"""Plot ablation timing, per-worker format/idle, and observed writer HOL."""
import argparse
import csv
import os
import pathlib
import statistics
import tempfile
from collections import defaultdict


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('directory',type=pathlib.Path)
    p.add_argument('--all-profiles',action='store_true',help='plot all selected profiles instead of fixed representative K/B')
    p.add_argument('--workers',type=int,default=4,help='worker count for diagnostic plots')
    p.add_argument('--size',type=int,default=32,help='representative K; queue also shows K/2 matched hard-max')
    p.add_argument('--budget',type=int,default=16384)
    a=p.parse_args()
    os.environ.setdefault('MPLCONFIGDIR',str(pathlib.Path(tempfile.gettempdir())/('fmt-mpl-'+str(os.getuid()))))
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    out=a.directory/'plots'; out.mkdir(exist_ok=True)
    def read(name):
        with (a.directory/name).open(newline='') as f: return list(csv.DictReader(f))
    def representative(r):
        if a.all_profiles: return True
        return (r['mode']=='single' or int(r['batch_size'])==a.size or
                (r['mode']=='queue' and int(r['batch_size'])==max(1,a.size//2))) and (
                r['mode'] not in ('size','adaptive') or int(r['target_bytes'])==a.budget)
    def label(r):
        mode=r['mode']
        budget=(' B'+r['target_bytes']) if mode in ('size','adaptive') else ''
        return '%s/%s K%s%s Q%s' % (r['scheduler'],mode,r['batch_size'],budget,r['queue'])
    summary=[r for r in read('summary.csv') if representative(r) and r['detail']=='0']
    workloads=[w for w in ('short','uniform','mixed','skewed') if any(r['workload']==w for r in summary)]
    if not workloads: p.error('no matching representative configurations')
    def figure(): return plt.subplots(2,2,figsize=(14,9),squeeze=False)
    def finish(fig,filename,title,handles):
        fig.suptitle(title,fontsize=13)
        fig.legend(list(handles.values()),list(handles),loc='lower center',ncol=3,fontsize=8)
        fig.tight_layout(rect=(0,.12,1,.94))
        for ext in ('png','svg'): fig.savefig(out/(filename+'.'+ext),dpi=160)
        plt.close(fig)
    for field,title,filename in [('median_elapsed_s','Median elapsed (s)','ablation_elapsed'),
                                 ('median_peak_rss_kib','Median peak RSS (MiB)','ablation_memory')]:
        fig,axes=figure(); handles={}
        for ax,workload in zip(axes.flat,workloads):
            groups=defaultdict(list)
            for row in summary:
                if row['workload']==workload: groups[label(row)].append(row)
            for name,rows in sorted(groups.items()):
                rows.sort(key=lambda r:int(r['workers']))
                x=[int(r['workers']) for r in rows]
                scale=1/1024 if 'rss' in field else 1
                line,=ax.plot(x,[float(r[field])*scale for r in rows],marker='o',label=name)
                if field=='median_elapsed_s':
                    ax.fill_between(x,[float(r['q25_elapsed_s']) for r in rows],
                                    [float(r['q75_elapsed_s']) for r in rows],alpha=.12,color=line.get_color())
                handles[name]=line
            ax.set(title=workload,xlabel='Worker threads',ylabel=title); ax.set_ylim(bottom=0); ax.grid(alpha=.2)
        for ax in list(axes.flat)[len(workloads):]: ax.set_visible(False)
        finish(fig,filename,title+('; selected profiles (see metadata)' if a.all_profiles else '; representative K=%s, budget=%s B' % (a.size,a.budget)),handles)
    worker_rows=[r for r in read('workers.csv') if representative(r) and int(r['workers'])==a.workers]
    for field,title,filename in [('worker_format_ns','Formatting wall time per worker (ms)','worker_load'),
                                 ('dispatch_idle_ratio','Dispatch condition-wait / dispatch observation','worker_idle')]:
        fig,axes=figure(); handles={}
        for ax,workload in zip(axes.flat,workloads):
            groups=defaultdict(lambda:defaultdict(list))
            for r in worker_rows:
                if r['workload']==workload: groups[label(r)][int(r['id'])].append(float(r[field]))
            for name,ids in sorted(groups.items()):
                scale=1/1e6 if field.endswith('_ns') else 1
                x=sorted(ids); y=[statistics.median(ids[i])*scale for i in x]
                line,=ax.plot(x,y,marker='o',label=name); handles[name]=line
            ax.set(title=workload,xlabel='Worker ID',ylabel=title); ax.set_ylim(bottom=0); ax.grid(alpha=.2)
        for ax in list(axes.flat)[len(workloads):]: ax.set_visible(False)
        finish(fig,filename,title+'; %d workers' % a.workers,handles)
    diag=[r for r in read('diagnostic_runs.csv') if representative(r) and int(r['workers'])==a.workers]
    fig,axes=figure(); handles={}
    for ax,workload in zip(axes.flat,workloads):
        groups=defaultdict(list)
        for r in diag:
            if r['workload']==workload: groups[label(r)].append(r)
        names=sorted(groups); positions=list(range(len(names)))
        total=[statistics.median(float(r['writer_wait_ns']) for r in groups[n])/1e6 for n in names]
        hol=[statistics.median(float(r['hol_wait_ns']) for r in groups[n])/1e6 for n in names]
        bars=ax.bar(positions,total,color='#bbbbbb',label='Writer wait API wall time')
        observed=ax.bar(positions,hol,color='#aa3377',label='Observed HOL portion')
        handles={'Writer wait API wall time':bars,'Observed HOL portion':observed}
        ax.set_xticks(positions); ax.set_xticklabels(names,rotation=35,ha='right',fontsize=7)
        ax.set(title=workload,ylabel='Wait time (ms)'); ax.grid(axis='y',alpha=.2)
    for ax in list(axes.flat)[len(workloads):]: ax.set_visible(False)
    finish(fig,'writer_hol','Writer waits; %d workers; separate stats-on probes to /dev/null' % a.workers,handles)
    print('Plots:',out)


if __name__=='__main__': main()
