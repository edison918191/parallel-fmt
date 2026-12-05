#!/usr/bin/env python3
"""Best-effort Linux environment inventory; no installation or mutation."""
import hashlib
import importlib.metadata
import json
import os
import pathlib
import platform
import shutil
import subprocess

ROOT=pathlib.Path(__file__).resolve().parents[1]

def capture(argv):
    try:
        p=subprocess.run(argv,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,timeout=15,cwd=ROOT)
        return {'argv':argv,'exit':p.returncode,'output':p.stdout}
    except (OSError,subprocess.TimeoutExpired) as e:return {'argv':argv,'unavailable':str(e)}

def available_cpus():
    count=len(os.sched_getaffinity(0)) if hasattr(os,'sched_getaffinity') else os.cpu_count() or 1
    for name in ('/sys/fs/cgroup/cpu.max','/sys/fs/cgroup/cpu/cpu.cfs_quota_us'):
        p=pathlib.Path(name)
        if p.exists():
            v=p.read_text().split()
            if name.endswith('cpu.max') and v[0]!='max':count=min(count,max(1,int(v[0])/int(v[1])))
            elif name.endswith('quota_us') and int(v[0])>0:
                period=pathlib.Path('/sys/fs/cgroup/cpu/cpu.cfs_period_us')
                if period.exists():count=min(count,max(1,int(v[0])/int(period.read_text())))
    return count

def inventory():
    commands=[['uname','-a'],['lscpu'],['free','-b'],['git','rev-parse','HEAD'],['git','status','--short'],
              ['gcc','--version'],['clang','--version'],['python3','--version'],['fmt','--version'],
              ['parallel','--version'],['/usr/bin/time','--version']]
    files={}
    for name in ('/etc/os-release','/proc/meminfo','/proc/self/cgroup','/proc/self/status',
                 '/sys/fs/cgroup/cpu.max','/sys/fs/cgroup/memory.max',
                 '/sys/fs/cgroup/cpu/cpu.cfs_quota_us','/sys/fs/cgroup/cpu/cpu.cfs_period_us',
                 '/sys/fs/cgroup/memory/memory.limit_in_bytes'):
        try:files[name]=pathlib.Path(name).read_text()
        except OSError:pass
    deps={}
    for name in ('matplotlib','numpy','Pillow'):
        try:deps[name]=importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:deps[name]='MISSING'
    return dict(platform=platform.platform(),architecture=platform.machine(),python=platform.python_version(),
                affinity=sorted(os.sched_getaffinity(0)) if hasattr(os,'sched_getaffinity') else None,
                available_cpus=available_cpus(),dependencies=deps,commands=[capture(c) for c in commands],files=files,
                build_environment={k:os.environ.get(k) for k in ('CC','CPPFLAGS','CFLAGS','LDFLAGS','LDLIBS')})

if __name__=='__main__':print(json.dumps(inventory(),indent=2))
