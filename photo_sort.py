# Photo Sort v2 - Python 3.8, one scan, grouped batch processing
import os, sys, fcntl, argparse, json, subprocess, tempfile, shutil, re
from pathlib import Path as P
from datetime import datetime as DT
from collections import defaultdict, Counter

ap=argparse.ArgumentParser()
ap.add_argument('source',type=P); ap.add_argument('target',type=P)
ap.add_argument('--dry-run',action='store_true')
a=ap.parse_args(); dry=a.dry_run
src=a.source.resolve(strict=True); dst=a.target.resolve()
if not src.is_dir() or src==dst or src in dst.parents or dst in src.parents: sys.exit('invalid roots')
lock=dst if dst.exists() else src
fd=os.open(lock,os.O_RDONLY|os.O_DIRECTORY)
fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
env=os.environ.get
tool=P(__file__).resolve().parent/env('EXIFTOOL_PATH','ExifTool/exiftool')
folders={k:env(k.upper()+'_DIR',k) for k in ('duplicate','error','logs')}
folders['logs']=env('LOG_DIR','logs')
fmt=env('FILENAME_FORMAT','DSC_%Y%m%d_%H%M%S'); layout=env('DIRECTORY_FORMAT','%Y/%m%d')
pattern=re.escape(fmt)
for code in ('Y','m','d','H','M','S'):
    pattern=pattern.replace('%'+code,'[0-9]{4}' if code=='Y' else '[0-9]{2}')
if '%' in pattern or '/' in fmt or not fmt: sys.exit('Invalid filename format')
for part in list(folders.values())+layout.split('/'):
    if not part or part.startswith('.') or '/' in part: sys.exit('Invalid directory')
counts=Counter(); planned={}; indexes={}

def log(kind,*args):
    counts[kind]+=1
    line=json.dumps([DT.now().isoformat(timespec='seconds'),kind,*map(str,args)],ensure_ascii=False)
    print(line,flush=True)
    if not dry:
        folder=src/folders['logs']; folder.mkdir(exist_ok=True)
        with (folder/DT.now().strftime('sort-%Y-%m.log')).open('a',encoding='utf8') as f: print(line,file=f)

def same(x,y):
    if x.stat().st_size!=y.stat().st_size: return False
    with x.open('rb') as l,y.open('rb') as r:
        while True:
            b=l.read(1048576)
            if b!=r.read(1048576): return False
            if not b: return True

def stamp(p):
    s=p.lstat(); return s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns

def move(p,q,kind):
    if os.path.lexists(q) or q in planned: raise FileExistsError(q)
    if stamp(p)!=initial[p]: raise RuntimeError('source changed')
    if dry: planned[q]=p
    else:
        q.parent.mkdir(parents=True,exist_ok=True)
        if q.parent.resolve()!=q.parent: raise RuntimeError('symlink directory')
        # Publish without replacing an existing file, even across DSM shares.
        try: os.link(p,q)
        except OSError as exc:
            if isinstance(exc,FileExistsError): raise
            with tempfile.TemporaryDirectory(dir=q.parent,prefix='.photo-sort-') as tmp:
                t=P(tmp)/'data'; shutil.copy2(p,t)
                with t.open('rb') as f: os.fsync(f.fileno())
                if not same(p,t): raise IOError('verification failed')
                os.link(t,q)
        if stamp(p)!=initial[p] or q.stat().st_size!=initial[p][2]: raise IOError('changed during transfer')
        p.unlink()
    log(kind,p,q)

def isolate(p,kind):
    q=src/folders[kind]/p.name; i=0
    while os.path.lexists(q) or q in planned:
        i+=1; q=q.with_name(f'{p.stem}_{i:02}{p.suffix}')
    move(p,q,kind)

def slots_for(day,base):
    if day not in indexes:
        index=defaultdict(lambda:defaultdict(dict))
        if day.exists():
            for q in day.iterdir():
                m=re.fullmatch('('+pattern+r')(?:_(\d+))?',q.stem)
                if m: index[m[1]][int(m[2] or 0)][q.suffix.lower()]=q
        indexes[day]=index
    return indexes[day][base]

def archive(group,dt):
    day=dst/dt.strftime(layout); base=dt.strftime(fmt)
    slots=slots_for(day,base); hits={}
    for p in group:
        for n,files in slots.items():
            q=files.get(p.suffix.lower())
            if q and same(p,planned.get(q,q)):
                hits[p]=n; break
    n=0
    if hits:
        n=next(iter(hits.values()))
        if any(p not in hits and p.suffix.lower() in slots[n] for p in group): n=0; hitslot=False
        else: hitslot=True
    else: hitslot=False
    if not hitslot:
        while n in slots: n+=1
    for p in sorted(group,key=lambda p:p in hits):
        if p in hits: isolate(p,'duplicate'); continue
        q=day/(base+(f'_{n:02}' if n else '')+p.suffix)
        move(p,q,'archive'); slots[n][p.suffix.lower()]=q

initial={}; groups=defaultdict(list)
def fail(e): raise e
for root,dirs,names in os.walk(src,onerror=fail):
    dirs[:]=sorted(d for d in dirs if d not in (*folders.values(),'logs','error','duplicate','@eaDir','#recycle') and not d.startswith('.'))
    for name in sorted(names):
        p=P(root)/name; ext=p.suffix.lower()
        if p.is_symlink() or not p.is_file() or name.startswith('.') or ext[1:] not in 'jpg jpeg nef mov mp4 heic heiv m4v'.split(): continue
        initial[p]=stamp(p)
        groups[(root,p.stem,ext if ext not in ('.jpg','.jpeg','.nef') else '')].append(p)
items=list(groups.values())
for i in range(0,len(items),48):
    batch=items[i:i+48]
    r=subprocess.run([tool,'-j','-CreateDate','-SubSecTimeDigitized',*[p for g in batch for p in g]],stdout=subprocess.PIPE)
    data={P(o['SourceFile']):o for o in json.loads(r.stdout)}
    def order(g):
        o=data.get(g[0],{}); return str(o.get('CreateDate')),str(o.get('SubSecTimeDigitized','')),g[0]
    for g in sorted(batch,key=order):
        try:
            parts=defaultdict(list)
            for p in g:
                o=data[p]
                if 'Error' in o: raise ValueError(o['Error'])
                if not o.get('CreateDate'): isolate(p,'error'); continue
                dt=DT.strptime(str(o['CreateDate'])[:19],'%Y:%m:%d %H:%M:%S')
                parts[dt].append(p)
            for dt,files in parts.items(): archive(files,dt)
        except Exception as e: log('failed',g,e)
if initial: log('summary',dict(counts))
else: print('No eligible files')
sys.exit(int(bool(counts['failed'])))
