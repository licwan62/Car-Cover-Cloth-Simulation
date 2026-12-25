"""Extract and verify an archived release under a NEW staging directory only."""
import hashlib,io,json,os,sys,tarfile
from pathlib import Path
from archive import NAME,STATE,require,storage
def restore(name,dest):
    require(NAME.fullmatch(name),'invalid version')
    receipt=json.loads((STATE/(name+'.json')).read_bytes())
    digest=receipt['sha256']
    key='releases/'+name+'/'+digest+'.tar.gz'
    require(key==receipt['key'],'wrong archive')
    data=storage.fetch(key,digest)
    dest.mkdir(mode=0o700)
    with tarfile.open(fileobj=io.BytesIO(data),mode='r:gz') as tar:
        for item in tar:
            rel=Path(item.name)
            require(rel.parts and rel.parts[0]==name and '..' not in rel.parts and (item.isdir() or item.isfile()),'unsafe entry')
            path=dest/rel
            if item.isdir():path.mkdir(exist_ok=True)
            else:
                with path.open('xb') as f:f.write(tar.extractfile(item).read())
                path.chmod(item.mode & 0o755)
    root=dest/name
    raw=(root/'release-manifest.json').read_bytes()
    require(hashlib.sha256(raw).hexdigest()==receipt['manifest'],'manifest mismatch')
    files=json.loads(raw)['files']
    actual={str(p.relative_to(root/'car')):hashlib.sha256(p.read_bytes()).hexdigest() for p in (root/'car').rglob('*') if p.is_file()}
    require(actual==files,'release differs from publisher manifest')
    print(name,len(files),'files restored and verified')
if __name__=='__main__':
    os.umask(0o022)
    restore(sys.argv[1],Path(sys.argv[2]))
