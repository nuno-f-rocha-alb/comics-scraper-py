# usage: bench.py <source_tree> <label> [runs]   (inside the comics-test image; /data, /bench, /out mounted)
import json, math, os, statistics, sys, time
src, label = sys.argv[1], sys.argv[2]
runs = int(sys.argv[3]) if len(sys.argv) > 3 else 30
sys.path.insert(0, "/bench")
from replica import build
from flame import Flame
root = "/tmp/bench"
build("/data", root)
os.chdir(root)                       # config.COMICS_BASE_DIR is the relative "comics"
os.environ.update(DB_PATH=f"{root}/comics.db", COMICS_BASE_DIR=f"{root}/comics")
sys.path.insert(0, src)
import logging
import web.worker; web.worker.start = lambda *a, **k: None
from fastapi.testclient import TestClient
import web.app as app
import retag_comics
logging.disable(logging.CRITICAL)    # same silence for old and new
client = TestClient(app.app)
list_ids = [r["id"] for r in client.get("/api/reading-lists").json()["reading_lists"]]
big = max(list_ids, key=lambda i: len(client.get(f"/api/reading-lists/{i}").json()["items"]))

would_tag = []
def fake_metadata(entry, number):    # no network: record what the scan WOULD tag
    would_tag.append([entry[0], entry[1], entry[2], number]); return None
retag_comics.get_comic_metadata = fake_metadata
series = retag_comics.load_series_from_db()

def scan():
    would_tag.clear(); errors = []
    for e in series:
        try: retag_comics.retag_series(e)
        except Exception as exc: errors.append([e[1], type(exc).__name__])
    return {"would_tag": sorted(would_tag), "errors": errors}

ops = {
    "reading_lists": lambda: client.get("/api/reading-lists").json(),
    "reading_list_detail": lambda: client.get(f"/api/reading-lists/{big}").json(),
    "series_overview": lambda: client.get("/api/series/overview").json(),
    "library_scan": scan,
}
res = {"times_ms": {}, "outputs": {"reading_list_details": [client.get(f"/api/reading-lists/{i}").json() for i in list_ids]}, "top": {}}
for name, fn in ops.items():
    n = 5 if name == "library_scan" else runs
    fn()                              # warm-up, not counted
    ts = []
    for _ in range(n):
        t = time.perf_counter(); out = fn(); ts.append((time.perf_counter() - t) * 1000)
    res["outputs"][name] = out
    s = sorted(ts)
    res["times_ms"][name] = {"n": n, "total": round(sum(s), 1), "median": round(statistics.median(s), 1), "p90": round(s[math.ceil(.9 * n) - 1], 1)}
    with Flame() as f:
        fn()
    f.write(f"/out/flame-{label}-{name}.html", f"{label}: {name}")
    res["top"][name] = f.top()
json.dump(res, open(f"/out/{label}.json", "w"), sort_keys=True)
print(json.dumps(res["times_ms"], indent=1))
for k, v in res["top"].items():
    print("==", k); [print(f"   {ms:8.1f} ms {pct:5.1f}%  {f}") for f, ms, pct in v]
