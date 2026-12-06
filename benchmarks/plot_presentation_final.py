#!/usr/bin/env python3
"""Render slide-sized figures from audited source_data; never alter archives."""
import argparse
import csv
import json
import os
import pathlib
os.environ.setdefault('MPLCONFIGDIR', '/tmp/fmt-presentation-matplotlib')
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch, FancyArrowPatch
import numpy as np
from PIL import Image, ImageDraw

COLORS = {'GNU fmt':'#666666','GNU':'#666666','GNU Parallel 4M':'#CC79A7',
          'GP pipepart 4M':'#CC79A7','Before runtime':'#E69F00','Before':'#E69F00',
          'Final Fixed32':'#0072B2','Final':'#0072B2','Pre-runtime Fixed32':'#0072B2',
          'Final (main only)':'#0072B2','Basic pool':'#999999','Refactored single':'#D55E00',
          'Fixed32':'#0072B2','Single':'#666666','Size32':'#009E73','Queue16':'#CC79A7',
          'Adaptive32':'#56B4E9','dynamic':'#0072B2','static':'#D55E00',
          'O2 / Fixed32':'#0072B2','O3 / Fixed32':'#009E73','O3 / Fixed128':'#CC79A7'}
KIND_COLORS = dict(zip(('short','uniform','mixed','skewed'),('#0072B2','#E69F00','#009E73','#CC79A7')))
plt.rcParams.update({'font.size':18,'axes.labelsize':20,'axes.titlesize':20,'xtick.labelsize':17,
                     'ytick.labelsize':17,'legend.fontsize':17,'svg.fonttype':'none',
                     'pdf.fonttype':42,'axes.spines.top':False,'axes.spines.right':False})


def data(folder, name):
    with (folder/'source_data'/(name+'.csv')).open() as stream:
        rows=list(csv.DictReader(stream))
    for row in rows:
        for key in row:
            if key not in ('label','workload','variant','mode','campaign','config_hash','panel','source','scheduler') and row[key]!='':
                try:row[key]=float(row[key])
                except ValueError:pass
    return rows


def figure(title, subtitle, panels=1):
    fig, axes=plt.subplots(1,panels,figsize=(16,9),squeeze=False)
    fig.suptitle(title,fontsize=26,y=.965)
    fig.text(.5,.91,subtitle,ha='center',fontsize=17)
    fig.subplots_adjust(left=.08,right=.97,bottom=.19,top=.78,wspace=.35)
    for ax in axes.flat:
        ax.grid(axis='y',alpha=.2);ax.set_axisbelow(True)
    return fig,list(axes.flat)


def export(fig, folder, name, note, legend=True):
    fig.text(.5,.055,note,ha='center',va='center',fontsize=14)
    if legend:
        handles,labels=fig.axes[0].get_legend_handles_labels()
        if handles:fig.legend(handles,labels,loc='upper center',bbox_to_anchor=(.5,.88),ncol=min(len(labels),4),frameon=False)
    fig.canvas.draw()
    renderer=fig.canvas.get_renderer()
    clipped=[]
    for artist in fig.findobj(matplotlib.text.Text):
        if artist.get_visible() and artist.get_text().strip():
            box=artist.get_window_extent(renderer)
            if box.x0 < -1 or box.y0 < -1 or box.x1 > fig.bbox.width+1 or box.y1 > fig.bbox.height+1:
                clipped.append(artist.get_text())
    if clipped:raise ValueError('Clipped text in '+name+': '+repr(clipped))
    for ext in ('png','svg','pdf'):fig.savefig(folder/(name+'.'+ext),dpi=150)
    plt.close(fig)


def grouped(ax, rows, categories, labels, key='median_s', scale=1, variability=False, workkey='workload'):
    width=.8/len(labels)
    for i,label in enumerate(labels):
        rs=[next(r for r in rows if r[workkey]==k and r['label']==label) for k in categories]
        values=[r[key]*scale for r in rs]
        errors=None
        if variability and key == 'median_s':
            errors=[[max(0,(r['median_s']-r['q25_s'])*scale) for r in rs],
                    [max(0,(r['q75_s']-r['median_s'])*scale) for r in rs]]
        if variability and key == 'rss_mib':
            errors=[[r['rss_mib']-r['rss_q25_mib'] for r in rs],[r['rss_q75_mib']-r['rss_mib'] for r in rs]]
        if variability and key == 'imbalance':
            errors=[[r['imbalance']-r['imbalance_min'] for r in rs],[r['imbalance_max']-r['imbalance'] for r in rs]]
        ax.bar(np.arange(len(categories))+(i-(len(labels)-1)/2)*width,values,width,
               label=label,color=COLORS.get(label,'#0072B2'),yerr=errors,capsize=3,
               edgecolor='white',linewidth=.7,hatch='//' if label=='static' else None)
    ax.set_xticks(np.arange(len(categories)));ax.set_xticklabels([k.replace('aux_','').replace('main_','').replace('_control',' lines').title() for k in categories])
    ax.set_ylim(bottom=0)


def simple(ax, rows, key='median_s', scale=1):
    labels=[r['label'] for r in rows];values=[r[key]*scale for r in rows]
    error=None
    if key=='median_s':error=[[max(0,(r['median_s']-r['q25_s'])*scale) for r in rows],[max(0,(r['q75_s']-r['median_s'])*scale) for r in rows]]
    if key=='rss_mib':error=[[r['rss_mib']-r['rss_q25_mib'] for r in rows],[r['rss_q75_mib']-r['rss_mib'] for r in rows]]
    ax.bar(np.arange(len(rows)),values,color=[COLORS.get(k,'#0072B2') for k in labels],yerr=error,capsize=4,width=.65)
    ax.set_xticks(np.arange(len(rows)));ax.set_xticklabels([s.replace('Refactored single','Refactored\nsingle').replace('Final (main only)','Final\n(main only)') for s in labels])
    ax.set_ylim(0,max(values)*1.3)
    for i,value in enumerate(values):ax.text(i,value+max(values)*.08,(('%.3f' if key=='median_s' and scale==1 else '%.1f')%value),ha='center',fontsize=19)


def diagrams(folder):
    def base(title):
        fig,ax=plt.subplots(figsize=(16,9));ax.set(xlim=(0,16),ylim=(0,9));ax.axis('off');fig.subplots_adjust(0,0,1,1)
        ax.text(8,8.5,title,ha='center',fontsize=27,weight='bold');return fig,ax
    def box(ax,x,y,w,h,text,color='#E8F2F8',fontsize=20):
        ax.add_patch(FancyBboxPatch((x,y),w,h,boxstyle='round,pad=0.08',facecolor=color,edgecolor='#23445B',linewidth=1.6))
        ax.text(x+w/2,y+h/2,text,ha='center',va='center',fontsize=fontsize)
    def arrow(ax,a,b,text=None):
        ax.add_patch(FancyArrowPatch(a,b,arrowstyle='-|>',mutation_scale=20,color='#23445B',linewidth=2))
        if text:ax.text((a[0]+b[0])/2,(a[1]+b[1])/2+.15,text,ha='center',fontsize=16)
    fig,ax=base('Final runtime: one main thread + Pthreads workers')
    box(ax,.5,1.2,4.6,6.5,'','#F3F6F8');ax.text(2.8,7.3,'MAIN THREAD',ha='center',fontsize=22,weight='bold')
    box(ax,1,5.6,3.6,1.15,'Stream parser\n32KiB read block\nTask + state snapshot',fontsize=18)
    box(ax,1,3.75,3.6,1.05,'Select + assemble\ncontiguous input arena')
    box(ax,1,1.65,3.6,1.25,'Ordered write + retire\nnext sequence only')
    arrow(ax,(2.8,5.55),(2.8,4.9));arrow(ax,(2.8,1.6),(2.8,.65),'stdout')
    box(ax,6.1,2,3.1,4.5,'','#FFF4DE');ax.text(7.65,6.05,'BOUNDED RING',ha='center',fontsize=21,weight='bold')
    for i,text in enumerate(('sequence n: ready','n+1: formatting','n+2: queued','... at most Q slots')):box(ax,6.4,4.9-i*.75,2.5,.5,text,'#FFFFFF',17)
    arrow(ax,(4.7,4.5),(6.0,4.5),'submit');arrow(ax,(6.0,2.55),(4.7,2.3),'write oldest')
    for y,name in ((5.7,'Worker 0'),(3.7,'Worker 1'),(1.7,'Worker W-1')):
        box(ax,10.6,y,4.7,1.4,name+'  |  private TLS\nformat each Task\nappend to batch output')
    arrow(ax,(9.3,5.2),(10.5,6.2),'claim');arrow(ax,(10.5,4.2),(9.3,3.7),'publish ready')
    ax.text(8,.25,'Dynamic FIFO or static cyclic ownership; main also parses, dispatches and writes.\nPer-task boundaries + Tab history/lookahead remain intact. No dedicated Writer thread.',ha='center',fontsize=17)
    export(fig,folder,'D01_architecture','',False)
    fig,ax=base('Before / after runtime: streaming and batch-level memory')
    for x,title,color in ((.6,'BEFORE RUNTIME (historical)','#FFF4DE'),(8.4,'STREAM (current default)','#E8F2F8')):
        box(ax,x,1.25,7,6.4,'',color);ax.text(x+3.5,7.15,title,ha='center',fontsize=22,weight='bold')
    left=['Full-file parse + TaskList','Read each Task / allocate input','Per-task open_memstream output','Write task results in order']
    right=['32KiB reader + one pending Task','One input arena per batch','format_task_into(): one output arena','One fwrite per batch + retire']
    for x,items in ((1,left),(8.8,right)):
        for i,text in enumerate(items):
            y=5.65-i*1.15;box(ax,x,y,6.2,.75,text,'#FFFFFF',20)
            if i<3:arrow(ax,(x+3.1,y-.04),(x+3.1,y-.36))
    ax.text(4.1,1.65,'Pipe input requires spooling',ha='center',va='center',fontsize=18)
    ax.text(11.9,1.65,'No full TaskList / pipe spool\nEligible small ring buffers may be reused',ha='center',va='center',fontsize=18)
    ax.text(8,.45,'Same Task/state and line breaking. Current eager also uses batch arenas.\nQ bounds batches, not bytes/RSS. A large paragraph still grows with input.',ha='center',va='center',fontsize=18)
    export(fig,folder,'D02_before_after','',False)


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('directory',type=pathlib.Path);a=p.parse_args();root=a.directory.resolve();out=root/'plots';out.mkdir(exist_ok=True);(root/'diagrams').mkdir(exist_ok=True)
    kinds=['short','uniform','mixed','skewed']
    r=data(root,'F01_overall');fig,(ax,)=figure('Runtime optimization reduces end-to-end time','Held-out seed43 | ~100MiB | width80 | W8, Q16, explicit Fixed32 | n=10')
    grouped(ax,r,kinds,['GNU fmt','GNU Parallel 4M','Before runtime','Final Fixed32'],variability=True);ax.set_ylabel('Wall time (s)')
    for i,k in enumerate(kinds):
        row=next(x for x in r if x['workload']==k and x['label']=='Final Fixed32');ax.text(i+.30,row['q75_s']+.045,'%.2f×'%row['speedup_before'],ha='center',fontsize=17,weight='bold')
    export(fig,out,'F01_overall','Bars: medians; error bars: IQR. Ratios compare matching pre-runtime O2 / final O2. GP: pipepart, 4M, ordered.')
    r=data(root,'F02_progression');fig,axes=figure('Two matched cohorts, not one cumulative speedup chain','Short paragraphs | W8, Q16 | O2 | ~100MiB | n=10',2)
    for ax,panel in zip(axes,dict.fromkeys(x['panel'] for x in r)):
        simple(ax,[x for x in r if x['panel']==panel]);ax.set_title(panel);ax.set_ylabel('Wall time (s)')
    export(fig,out,'F02_progression','Left: historical pre-Tab-fix binary; byte-correct Short input. Right: corrected pre-runtime vs final; both Fixed32.\nDifferent input seeds / versions: do not multiply ratios across panels.',False)
    r=data(root,'F03_scaling');fig,axes=figure('Scaling improves, then main-thread overhead and granularity limit gains','Final O2 / Fixed32 | seed44 | ~32MiB | Q=2W | n=7',2)
    for k in kinds:
        rs=[x for x in r if x['workload']==k];ws=[x['workers'] for x in rs]
        for ax,key in zip(axes,('relative_speedup','efficiency')):
            ax.plot(ws,[x[key] for x in rs],marker='o',label=k.title(),color=KIND_COLORS[k],linewidth=2.5)
            t1=rs[0]['median_s'];denom=np.array(ws) if key=='efficiency' else 1
            ax.fill_between(ws,np.array([t1/x['q75_s'] for x in rs])/denom,np.array([t1/x['q25_s'] for x in rs])/denom,color=KIND_COLORS[k],alpha=.12)
    for ax in axes:
        ax.axvspan(12.5,16.7,color='#999999',alpha=.15);ax.set_xticks([1,2,4,8,16]);ax.set_xlim(.5,16.7);ax.set_ylim(bottom=0);ax.set_xlabel('Requested workers p')
    axes[0].set_ylabel('Relative speedup T1 / Tp');axes[1].set_ylabel('Worker-based efficiency T1 / (p × Tp)');axes[1].axhline(1,color='#666666',linestyle='--')
    export(fig,out,'F03_scaling','W16 is oversubscribed on 12 logical CPUs. Main also uses CPU; efficiency is worker-normalized.\nBands: Tp IQR with fixed T1 median (not confidence intervals). Relative, not GNU-normalized, speedup.')
    r=data(root,'F04_partition');fig,axes=figure('Useful work depends on semantic boundaries, not only input bytes','Historical corrected pre-runtime O2 | seed43 | ~16MiB | W8 | n=10',2)
    grouped(axes[0],r,['blank_control','indent','continuous'],['GNU','GP pipepart 4M','Pre-runtime Fixed32'],variability=True);axes[0].set_ylabel('Wall time (s)');axes[0].set_xticklabels(['Blank lines','Indentation','Continuous'])
    axes[1].axis('off');table=[]
    for k in ('blank_control','indent','continuous'):
        gp=next(x for x in r if x['workload']==k and x['variant']=='GP-pipepart-tuned');ours=next(x for x in r if x['workload']==k and x['variant']=='F')
        table.append([{'blank_control':'Blank lines','indent':'Indentation','continuous':'Continuous'}[k],format(int(gp['gp_jobs']),','),format(int(ours['parser_tasks']),','),str(int(ours['workers_assigned']))])
    t=axes[1].table(cellText=table,colLabels=['Input','GP jobs','Our tasks','Assigned\nworkers'],loc='center',cellLoc='center',colWidths=[.34,.20,.23,.23]);t.auto_set_font_size(False);t.set_fontsize(16);t.scale(1,2.5)
    export(fig,out,'F04_partition','GP 20161222: blank-line recend, pipepart 4M, -k. Jobs / tasks / assigned workers are distinct observations.\nSame canonical words, slightly different byte counts. Final runtime is not timed in this historical partition cohort.')
    r=data(root,'F05_batching');fig,axes=figure('Batching trades dispatch overhead against working memory','Historical pre-Tab-fix binary | byte-correct workloads | seed43, ~16MiB | W8, Q32 | n=10',2)
    normalized=[]
    for row in r:
        x=dict(row);base=next(x['median_s'] for x in r if x['workload']==row['workload'] and x['label']=='Single')
        for key in ('median_s','q25_s','q75_s'):x[key]/=base
        normalized.append(x)
    labels=['Single','Fixed32','Size32','Queue16','Adaptive32'];categories=['aux_'+k for k in kinds]
    grouped(axes[0],normalized,categories,labels,variability=True);axes[0].set_ylabel('Wall time / Single median')
    grouped(axes[1],r,categories,labels,key='rss_mib',variability=True);axes[1].set_ylabel('Peak process RSS (MiB)')
    export(fig,out,'F05_batching','Timing error bars: IQR / fixed Single median. Memory bars: median peak RSS.\nQueue uses base K16, caps 4/16/32; Fixed/Size/Adaptive max32. These are policy alternatives, not accumulated gains.')
    r=data(root,'F06_memory');fig,axes=figure('Streaming cuts Short memory; Mixed Fixed32 still regresses','Held-out final vs corrected pre-runtime | O2 | seed43, ~100MiB | W8, Q16 | n=10',2)
    for ax,mode in zip(axes,('fixed','adaptive')):
        grouped(ax,[x for x in r if x['mode']==mode],kinds,['Before','Final'],key='rss_mib',variability=True);ax.set_title(mode.title()+'32');ax.set_ylabel('Peak process RSS (MiB)')
    export(fig,out,'F06_memory','Short Fixed32: 50.45 → 2.25MiB. Mixed Fixed32: 8.47 → 11.13MiB; Adaptive32: 4.09 → 3.35MiB.\nGP process-tree RSS is unmeasured and excluded. A ring/cache bound is not a process-memory bound.')
    r=data(root,'F07_scheduling');fig,axes=figure('Cyclic ownership can leave heavy batches on one worker','Historical broadcast implementation | O2, Fixed32 | seed43, ~16MiB | W8, Q32',2)
    grouped(axes[0],r,kinds,['dynamic','static'],variability=True);axes[0].set_ylabel('Wall time (s), n=10')
    grouped(axes[1],r,kinds,['dynamic','static'],key='imbalance',variability=True);axes[1].set_ylabel('Max / mean cumulative formatter time');axes[1].axhline(1,color='#666666',linestyle='--')
    export(fig,out,'F07_scheduling','Imbalance: median of 3 separate schema1 diagnostic runs; error bars: min–max; not CPU utilization.\nCurrent static uses targeted owner signaling. This historical load-balance plot is not a current static speed claim.')
    r=data(root,'F08_writer');fig,axes=figure('A bounded ordering window still has time / memory trade-offs','Historical pre-Tab-fix | Mixed, seed43, ~16MiB | W4, Fixed32 | Q sweep',2)
    q=[x['queue'] for x in r];axes[0].errorbar(q,[x['median_s']*1e3 for x in r],yerr=[[(x['median_s']-x['q25_s'])*1e3 for x in r],[(x['q75_s']-x['median_s'])*1e3 for x in r]],fmt='o-',capsize=3,color='#0072B2',label='Wall time');axes[0].set_ylabel('Wall time (ms), n=10');axes[0].set_xlabel('Outstanding batch capacity Q');axes[0].set_ylim(bottom=0)
    twin=axes[0].twinx();twin.plot(q,[x['rss_mib'] for x in r],'s--',color='#D55E00',label='Peak RSS');twin.set_ylabel('Peak RSS (MiB)',color='#D55E00');twin.set_ylim(bottom=0)
    axes[1].errorbar(q,[x['hol_ms'] for x in r],yerr=[[x['hol_ms']-x['hol_min'] for x in r],[x['hol_max']-x['hol_ms'] for x in r]],fmt='o-',capsize=4,color='#0072B2');axes[1].set_ylabel('HOL wait (ms), diagnostic n=3');axes[1].set_xlabel('Outstanding batch capacity Q');axes[1].set_ylim(bottom=0)
    for ax in axes:ax.set_xscale('log',base=2);ax.set_xticks(q);ax.set_xticklabels([str(int(x)) for x in q])
    export(fig,out,'F08_writer','Left: timing/RSS medians (blue time, orange dashed RSS). Right: separate HOL median with min–max.\nQ bounds outstanding batches, not bytes or RSS. Earliest-batch dependencies remain; there is no dedicated Writer thread.',False)
    r=data(root,'F09_correctness');fig,axes=figure('Cross-task state needs history and delayed indentation lookahead','Paired Tab matrix: identical 405 fixture / width combinations',2)
    axes[0].bar([0,1],[x['match'] for x in r],color='#0072B2',label='MATCH');axes[0].bar([0,1],[x['invalid'] for x in r],bottom=[x['match'] for x in r],color='#D55E00',label='INVALID');axes[0].set_xticks([0,1]);axes[0].set_xticklabels([x['label'] for x in r]);axes[0].set_ylabel('Exact-output comparisons');axes[0].set_ylim(0,450)
    for i,x in enumerate(r):axes[0].text(i,415,'%d / 405 MATCH'%int(x['match']),ha='center',fontsize=18)
    axes[1].axis('off');axes[1].text(.02,.95,'Separate archived final gates\n\n2,610 strict Tab cases: MATCH\n1,028 stream/full-parser cases: PASS\n840 ASan/UBSan fault cases: PASS\n\nTSan: BLOCKED (missing library)\n\nDefault fmt mode only;\n-c / -t / -p are unsupported.',va='top',fontsize=20,linespacing=1.35)
    export(fig,out,'F09_correctness','Paired before/after is a corrected pre-runtime cohort, not the 2,610-case denominator.\nLookahead applies at final input exhaustion; applying it at task entry would affect early long-paragraph flushes.')
    r=data(root,'F10_sensitivity');fig,axes=figure('Compiler and batch-size tuning are separate effects','Final runtime | Short, seed43, ~100MiB | W8, Q16 | n=10',2)
    simple(axes[0],r,scale=1e3);axes[0].set_ylabel('Wall time (ms)');simple(axes[1],r,key='rss_mib');axes[1].set_ylabel('Peak process RSS (MiB)')
    export(fig,out,'F10_sensitivity','O2/F32 vs O3/F32 isolates compiler settings; O3/F32 vs O3/F128 isolates K at O3.\nO3 is not universally faster. O3/F128 vs pre-runtime O2/F32 is a combined code + compiler + configuration contrast.',False)
    r=data(root,'F11_continuous');fig,axes=figure('One continuous paragraph remains a memory / parallelism limit','Matched seed43, ~100MiB | O2 | width80 | n=10',2)
    simple(axes[0],r);axes[0].set_ylabel('Wall time (s)');simple(axes[1],r,key='rss_mib');axes[1].set_ylabel('Peak process RSS (MiB)')
    export(fig,out,'F11_continuous','Final: one task, one batch, main executor, zero Pthreads workers. ~201.5MiB vs GNU ~1.53MiB.\nThe ~1.36× before/final gain is runtime work reduction, not task-level parallel scaling.',False)
    r=data(root,'F12_default_single');fig,(ax,)=figure('Default single policy does not win in every cell','O2 | seed44, ~16MiB | W4, Q8 | explicit Single | n=7')
    grouped(ax,r,kinds,['Before','Final'],variability=True);ax.set_ylabel('Wall time (s)');export(fig,out,'F12_default_single','Short W4: 386.6 → 413.9ms (~7% slower). Fixed/Adaptive primary gains are not default-CLI guarantees.')
    diagrams(root/'diagrams')
    paths=sorted(out.glob('*.png'))+sorted((root/'diagrams').glob('*.png'))
    contact=Image.new('RGB',(2400,420*int(np.ceil(len(paths)/3))),'#E8ECF0');draw=ImageDraw.Draw(contact)
    for i,path in enumerate(paths):
        pic=Image.open(path).convert('RGB');pic.thumbnail((780,380));x=(i%3)*800;y=(i//3)*420;contact.paste(pic,(x+(800-pic.width)//2,y+25));draw.text((x+15,y+5),path.stem,fill='#111111')
    contact.save(root/'contact_sheet.png');print('Rendered',len(paths),'figures / diagrams:',root)


if __name__=='__main__':main()
