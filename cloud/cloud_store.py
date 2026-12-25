"""Private OSS for the gallery. All object names include their content digest."""
import hashlib, io, json, sys, threading
from pathlib import Path
sys.path.append('/opt/fit-cloud/oss_lib')
import alibabacloud_oss_v2 as oss

BUCKET='vehicle-gallary'
PREFIX='fit-cloud/images-v1/'
_local=threading.local()

def client():
    if not hasattr(_local,'client'):
        creds=json.loads(Path('/etc/fit-cloud/oss.json').read_bytes())
        cfg=oss.config.load_default()
        cfg.region='cn-hangzhou'
        cfg.endpoint='https://oss-cn-hangzhou-internal.aliyuncs.com'
        cfg.credentials_provider=oss.credentials.StaticCredentialsProvider(*creds)
        _local.client=oss.Client(cfg)
    return _local.client

def fetch(key,digest):
    result=client().get_object(oss.GetObjectRequest(bucket=BUCKET,key=PREFIX+key))
    with result.body as body:
        data=body.read()
    if hashlib.sha256(data).hexdigest()!=digest:
        raise IOError("OSS content mismatch")
    return data

def upload(key,stream,digest):
    client().put_object(oss.PutObjectRequest(bucket=BUCKET,key=PREFIX+key,body=stream))
    result=client().get_object(oss.GetObjectRequest(bucket=BUCKET,key=PREFIX+key))
    h=hashlib.sha256()
    with result.body as body:
        for chunk in body.iter_bytes():
            h.update(chunk)
    if h.hexdigest()!=digest:
        raise IOError("OSS verification failed")

def store(group,data):
    digest=hashlib.sha256(data).hexdigest()
    upload(group+'/'+digest,io.BytesIO(data),digest)
    return digest

def archive(path):
    with path.open('rb') as f:
        digest=hashlib.file_digest(f,'sha256').hexdigest()
        f.seek(0)
        upload('archive/'+digest,f,digest)
    return digest


def pack(data):
    return store('data',data) if Path(__file__).resolve().parent == Path('/opt/fit-cloud') else data

def unpack(value):
    return fetch('data/'+value,value) if isinstance(value,str) else value

def lookup(group,name):
    path=Path('/etc/fit-cloud/media.json')
    return json.loads(path.read_bytes()).get(group+'/'+name) if path.exists() else None
