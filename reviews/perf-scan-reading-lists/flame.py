# Dependency-free flame graph: deterministic profiler (sys.setprofile) -> collapsed stacks -> one HTML file.
import html, sys, time, threading, collections

IDLE = ("lock.acquire", "epoll.poll", "SimpleQueue.get")   # threads waiting for work, not work

class Flame:
    def __init__(self):
        self.self_time = collections.Counter(); self.local = threading.local(); self.on = False
    def _hook(self, frame, event, arg):
        if not self.on: return
        now = time.perf_counter()
        st = getattr(self.local, "st", None)
        if st is None:
            st = self.local.st = []; self.local.last = now
        if st:
            self.self_time[tuple(st)] += now - self.local.last
        if event == "call":
            c = frame.f_code; st.append(f"{c.co_filename.rsplit('/', 2)[-2]}/{c.co_filename.rsplit('/', 1)[-1]}:{c.co_name}" if "/" in c.co_filename else c.co_name)
        elif event == "c_call":
            st.append(f"[C] {getattr(arg, '__module__', '') or ''}.{arg.__qualname__}")
        elif st:
            st.pop()
        self.local.last = time.perf_counter()
    def __enter__(self):
        self.on = True; threading.setprofile(self._hook); sys.setprofile(self._hook); return self
    def __exit__(self, *a):
        self.on = False
        sys.setprofile(None); threading.setprofile(None)
    def _busy(self):
        return [(k, v) for k, v in dict(self.self_time).items() if not k[-1].endswith(IDLE)]
    def write(self, path, title):
        tree = {"v": 0.0, "c": {}}
        for stack, v in self._busy():
            node = tree; node["v"] += v
            for f in stack:
                node = node["c"].setdefault(f, {"v": 0.0, "c": {}}); node["v"] += v
        total = tree["v"] or 1
        out = []; depth_max = [0]
        def walk(node, name, x, d):
            w = node["v"] / total * 100
            if w < 0.2: return
            depth_max[0] = max(depth_max[0], d)
            tip = html.escape(f"{name} — {node['v']*1000:.1f} ms ({w:.1f}%)", quote=True)
            out.append(f'<div title="{tip}" style="left:{x:.3f}%;width:{w:.3f}%;top:{d*17}px;background:hsl({hash(name)%50+5},85%,65%)">{html.escape(name)}</div>')
            for k, ch in sorted(node["c"].items()):
                walk(ch, k, x, d + 1); x += ch["v"] / total * 100
        walk(tree, "all", 0.0, 0)
        open(path, "w", encoding="utf-8").write(
            f"<!doctype html><meta charset=utf-8><title>{title}</title><style>body{{font:11px monospace;margin:8px}}#f{{position:relative;height:{(depth_max[0]+1)*17}px}}"
            f"#f div{{position:absolute;height:16px;overflow:hidden;white-space:nowrap;box-sizing:border-box;border-right:1px solid #fff}}</style><h3>{title} — {total*1000:.0f} ms profiled (hover for detail)</h3><div id=f>{''.join(out)}</div>")
    def top(self, n=12):
        by = collections.Counter()
        for stack, v in self._busy():
            by[stack[-1]] += v
        total = sum(by.values()) or 1
        return [(f, round(v * 1000, 1), round(v / total * 100, 1)) for f, v in by.most_common(n)]
