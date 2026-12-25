"""Private OSS delivery for the comparison viewer. Sign only published filenames."""
from datetime import timedelta
from functools import lru_cache
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent
PREFIX = "fit-cloud/compare/glb-v1/"
BUCKET = "vehicle-gallary"
CONFIG = Path("/etc/fit-cloud/compare-oss.json")


@lru_cache(maxsize=1)
def published():
    return frozenset(json.loads((ROOT / "compare_models.json").read_bytes()))


@lru_cache(maxsize=1)
def signer():
    vendor = str(ROOT / "oss_lib")
    if vendor not in sys.path:
        sys.path.append(vendor)
    import alibabacloud_oss_v2 as oss

    settings = json.loads(CONFIG.read_bytes())
    cfg = oss.config.load_default()
    cfg.region = "cn-hangzhou"
    cfg.endpoint = "https://oss-cn-hangzhou.aliyuncs.com"
    cfg.credentials_provider = oss.credentials.StaticCredentialsProvider(
        settings["access_key_id"], settings["access_key_secret"]
    )
    return oss.Client(cfg), oss.GetObjectRequest


def model_url(name):
    if name not in published():
        return None
    client, request_type = signer()
    return client.presign(
        request_type(bucket=BUCKET, key=PREFIX + name),
        expires=timedelta(seconds=60),
    ).url
