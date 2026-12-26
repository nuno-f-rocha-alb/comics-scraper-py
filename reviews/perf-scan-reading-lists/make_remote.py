# usage: make_remote.py <source_tree> <rounds> > script.py
# Emits a self-contained script that runs <source_tree> from memory inside the prod container against the real
# library (read-only DB URI, logging disabled, no network: metadata lookup is replaced). Writes nothing.
import json, os, sys
tree, rounds = sys.argv[1], int(sys.argv[2])
srcs = {}
for top in ("util.py", "config.py", "retag_comics.py", "web", "metadata", "downloader", "comic_search"):
    p = os.path.join(tree, top)
    files = [p] if p.endswith(".py") else [os.path.join(r, f) for r, _, fs in os.walk(p) for f in fs if f.endswith(".py")]
    for f in files:
        mod = os.path.relpath(f, tree).replace(os.sep, "/")[:-3].removesuffix("/__init__")
        srcs[mod.replace("/", ".")] = (open(f, encoding="utf-8").read(), os.path.isdir(os.path.join(tree, mod)))
print("SRCS =", repr(srcs))
print("ROUNDS =", rounds)
print(r'''
import sys, os, time, json, math, statistics, logging, logging.handlers, importlib.abc, importlib.util
sys.dont_write_bytecode = True
class Mem(importlib.abc.MetaPathFinder, importlib.abc.Loader):
    def find_spec(self, name, path=None, target=None):
        if name in SRCS:
            return importlib.util.spec_from_loader(name, self, is_package=SRCS[name][1])
    def exec_module(self, m):
        m.__file__ = "/app/" + m.__name__.replace(".", "/") + ".py"
        exec(compile(SRCS[m.__name__][0], m.__file__, "exec"), m.__dict__)
sys.meta_path.insert(0, Mem())
logging.handlers.TimedRotatingFileHandler = lambda *a, **k: logging.NullHandler()
logging.disable(logging.CRITICAL)
os.environ["DB_PATH"] = "file:/app/cache/comics.db?mode=ro&uri=true"
os.chdir("/app")
import web.app as app, retag_comics
from web.database import SessionLocal
from web.models import ReadingList, ReadingListItem

def stats(ts):
    s = sorted(ts)
    return {"n": len(s), "total_ms": round(sum(s), 1), "median_ms": round(statistics.median(s), 2), "p90_ms": round(s[math.ceil(.9*len(s))-1], 2)}
def timed(fn):
    t = time.perf_counter(); out = fn(); return (time.perf_counter()-t)*1000, out
def call(fn, *a):
    with SessionLocal() as db:
        return fn(*a, db)

res = {"times": {}, "outputs": {}}
with SessionLocal() as db:
    ids = [r.id for r in db.query(ReadingList).all()]
    big = max(ids, key=lambda i: db.query(ReadingListItem).filter_by(reading_list_id=i).count())
for name, args in (("reading_lists", (app.api_reading_lists,)), ("reading_list_detail", (app.api_reading_list_detail, big)),
                   ("series_overview", (app.api_series_overview,))):
    call(*args)
    ts = []
    for _ in range(20):
        ms, out = timed(lambda: call(*args)); ts.append(ms)
    res["times"][name] = stats(ts); res["outputs"][name] = out
res["outputs"]["reading_list_details"] = [call(app.api_reading_list_detail, i) for i in ids]

would, per_file = [], []
def fake(entry, number):
    would.append([entry[0], entry[1], entry[2], number]); return None
retag_comics.get_comic_metadata = fake
real_has = retag_comics.has_metadata
checked = {}
def has(p):
    ms, v = timed(lambda: real_has(p)); per_file.append(ms); checked[p] = v; return v
retag_comics.has_metadata = has
series = retag_comics.load_series_from_db()
for rnd in range(ROUNDS):
    would.clear(); per_file.clear(); errors = []
    def scan():
        for e in series:
            try: retag_comics.retag_series(e)
            except Exception as exc: errors.append([e[1], type(exc).__name__])
    ms, _ = timed(scan)
    res["times"][f"library_scan_round{rnd+1}"] = {"wall_ms": round(ms), "per_file_check": stats(per_file)}
res["outputs"]["library_scan"] = {"would_tag": sorted(would), "errors": errors, "checked": checked}
print(json.dumps(res, sort_keys=True, default=str))
''')
