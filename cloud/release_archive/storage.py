"""Private OSS for website releases. All object names include their content digest."""
import hashlib, io, json, sys, threading
from pathlib import Path
sys.path.append('/opt/car-archive/oss_lib')
import alibabacloud_oss_v2 as oss

BUCKET='vehicle-gallary'
PREFIX='car-publish/v1/'
_local=threading.local()

def client():
    if not hasattr(_local,'client'):
        creds=json.loads(Path('/etc/car-publish/oss.json').read_bytes())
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

