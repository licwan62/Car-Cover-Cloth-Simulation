"""Upload closed website releases and verify each copy before retention cleanup."""
import concurrent.futures,contextlib,datetime,fcntl,hashlib,json,os,re,shutil,stat,subprocess,sys,tempfile,traceback,zlib
from pathlib import Path
import storage
R=Path('/srv/car-publish/releases')
LIVE=Path('/srv/www/car')
STATE=Path('/var/lib/car-archive')
NAME=re.compile(r'(?:[0-9a-f]{16}-[0-9a-f]{12}|2026-11-09_03-1a1cb7ab4ce)')
def require(ok,reason):
    if not ok: raise RuntimeError(reason)
@contextlib.contextmanager
def lock():
    with (R.parent/'.publish.lock').open('a') as f:
        fcntl.flock(f,fcntl.LOCK_EX)
        yield
def plan():
    require(R.resolve()==R and LIVE.is_symlink(),'unsafe root')
    active=LIVE.resolve(strict=True)
    require(active.parent.parent==R and active.name=='car','unknown live path')
    versions=[p for p in R.iterdir() if NAME.fullmatch(p.name) and not p.is_symlink() and p.is_dir()]
    require(active.parent in versions,'unmanaged release')
    versions.remove(active.parent)
    versions.sort(key=lambda p:p.stat().st_mtime_ns,reverse=True)
    return versions[4:]
def info(p):
    require(p.parent==R and p.resolve(strict=True)==p and NAME.fullmatch(p.name),'bad directory')
    m=p/'release-manifest.json'
    require(m.is_file() and not m.is_symlink() and (p/'car').is_dir() and not (p/'car').is_symlink(),'bad tree')
    raw=m.read_bytes()
    d=json.loads(raw)
    require('index.html' in d['files'],'missing entry')
    return dict(name=p.name,published=d['published_at'],manifest=hashlib.sha256(raw).hexdigest(),files=len(d['files']),inode=p.stat().st_ino,mtime=p.stat().st_mtime_ns)
def pack(p,dest):
    h=hashlib.sha256()
    compressor=zlib.compressobj(1,zlib.DEFLATED,31)
    with dest.open('wb') as out,subprocess.Popen(['tar','--format=gnu','-cf','-',p.name],cwd=R,stdout=subprocess.PIPE) as proc:
        while data:=proc.stdout.read(262144):
            b=compressor.compress(data)
            out.write(b);h.update(b)
        b=compressor.flush();out.write(b);h.update(b)
        require(proc.wait()==0,'tar failed')
    return h.hexdigest()
def archive(p):
    with lock():
        if p not in plan():return
        before=info(p)
    with tempfile.TemporaryDirectory(dir=STATE) as t:
        dest=Path(t)/'site.tar.gz'
        digest=pack(p,dest)
        key='releases/'+p.name+'/'+digest+'.tar.gz'
        with dest.open('rb') as f: storage.upload(key,f,digest)
        receipt=dict(**before,key=key,sha256=digest,bytes=dest.stat().st_size)
        raw=json.dumps(receipt,sort_keys=True).encode()
        storage.upload('receipts/'+p.name+'/'+digest+'.json',storage.io.BytesIO(raw),hashlib.sha256(raw).hexdigest())
        tmp=Path(t)/'receipt'
        tmp.write_bytes(raw)
        with lock():
            if p not in plan() or info(p)!=before:raise RuntimeError('release changed')
            tmp.replace(STATE/(p.name+'.json'))
            if '--prune' in sys.argv:
                require(shutil.rmtree.avoids_symlink_attacks and p.resolve()==p and not p.is_mount(),'unsafe deletion')
                target=STATE/('verified-'+p.name)
                require(not target.exists() and not target.is_symlink(),'quarantine occupied')
                p.rename(target)
        if '--prune' in sys.argv:shutil.rmtree(target)
        print('verified',p.name,receipt['bytes'],flush=True)
def main():
    os.umask(0o077)
    with (STATE/'run.lock').open('a') as f:
        fcntl.flock(f,fcntl.LOCK_EX)
        with lock():items=plan()
        print('candidates',len(items),flush=True)
        if '--one' in sys.argv:items=items[-1:]
        failed=0
        with concurrent.futures.ThreadPoolExecutor(3) as pool:
            futures={pool.submit(archive,p):p for p in reversed(items)}
            for fut in concurrent.futures.as_completed(futures):
                if fut.exception():
                    print('error',futures[fut].name,type(fut.exception()).__name__,flush=True)
                    failed+=1
        print('failed',failed,flush=True)
        return int(bool(failed))
if __name__=='__main__':sys.exit(main())
