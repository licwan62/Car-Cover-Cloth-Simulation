"""Use F1's audited upload API in the reviewer's current request."""

import json, time, hashlib
from urllib.request import Request, urlopen
from urllib.error import HTTPError
from flask import request, abort

URL = "http://127.0.0.1:8856/api/v1/cover-fits"


def invoke(path="", payload=None, key=None):
    headers = {
        "Authorization": request.headers.get("Authorization", ""),
        "X-Fit-Request": "1",
    }
    method = "GET"
    if isinstance(payload, bytes):
        method = "PUT"
    elif payload is not None:
        method = "POST"
        headers.update({"Content-Type": "application/json", "Idempotency-Key": key})
        payload = json.dumps(payload, sort_keys=True).encode()
    try:
        with urlopen(
            Request(URL + path, data=payload, headers=headers, method=method),
            timeout=25,
        ) as r:
            return json.load(r)
    except HTTPError as e:
        abort(e.code if e.code in [401, 403, 409] else 502)
    except OSError:
        abort(502)


def publish(j, raw):
    key = "simulation-" + j["id"]
    files = [
        dict(name=key + ".zip", size=len(raw), sha=hashlib.sha256(raw).hexdigest())
    ]
    jid = invoke("/imports", dict(files=files), key + "-upload")["id"]
    end = time.monotonic() + 34
    while True:
        status = next((x for x in invoke("/jobs")["items"] if x["id"] == jid), None)
        if not status or status["state"] in ("失败", "已取消", "已暂停"):
            abort(502)
        if status["state"] == "上传中":
            off = status["offset"]
            invoke("/imports/" + jid + "?offset=" + str(off), raw[off : off + 2**21])
        elif status["state"] in ("待确认", "完成"):
            break
        else:
            time.sleep(0.35)
        if time.monotonic() > end:
            abort(504)
    (item,) = status["items"]
    if item.get("error") or not item.get("complete"):
        abort(502)
    review = j["review"]
    body = dict(
        job=jid,
        item=item["id"],
        mode="skip",
        category="实验",
        size=j["size"] or item["size"],
        note="301 模拟 · " + j["history_id"] + " · " + j["svg"],
        source_version=review["source_version"],
        links=[
            dict(type="精确模拟", basis=review["note"], vehicle_id=review["vehicle_id"])
        ],
    )
    fit = invoke("", body, key + "-fit")
    return dict(fit_id=fit["id"], import_id=jid, reused=fit.get("reused", False))
