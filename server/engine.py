"""
ESP32 Studio - execution engine.

Compiles a diagram (blocks + wires) into an ordered schedule and runs it in a
background thread, exchanging data with the ESP32 board(s) once per step/frame.

Modes
  control : one sample per step; the PC reads inputs and sets outputs over USB.
            Best for feedback control, digital I/O, servos, sensors. ~1-500 Hz.
  stream  : the board samples its analog inputs (and plays DAC data) on its own
            hardware timer; the diagram processes a frame of N samples at a time.
            Best for scopes, filters, FFT. Up to 10 kHz (16 kS/s total).

Feedback loops inside the diagram must contain an Integrator, Unit Delay or a
strictly-proper Transfer Function (these "break" the loop).
"""
import threading
import time
import traceback
import collections

import numpy as np

from blocks import REGISTRY, BlockError
import hardware


class CompileError(Exception):
    def __init__(self, msg, block=None):
        super().__init__(msg)
        self.block = block


class Ctx:
    pass


def _tarjan(nodes, edges):
    index, low, onstack, stack, sccs = {}, {}, set(), [], []
    counter = [0]

    def strong(v):
        index[v] = low[v] = counter[0]
        counter[0] += 1
        stack.append(v)
        onstack.add(v)
        for w in edges.get(v, ()):
            if w not in index:
                strong(w)
                low[v] = min(low[v], low[w])
            elif w in onstack:
                low[v] = min(low[v], index[w])
        if low[v] == index[v]:
            comp = []
            while True:
                w = stack.pop()
                onstack.discard(w)
                comp.append(w)
                if w == v:
                    break
            sccs.append(comp)

    import sys
    sys.setrecursionlimit(max(10000, sys.getrecursionlimit()))
    for v in nodes:
        if v not in index:
            strong(v)
    return sccs


def compile_diagram(diagram):
    blocks = collections.OrderedDict()
    errors = []
    for b in diagram.get("blocks", []):
        cls = REGISTRY.get(b.get("type"))
        if cls is None:
            errors.append(CompileError(f"unknown block type '{b.get('type')}'", b.get("id")))
            continue
        if cls.__name__ == "Note":
            continue
        try:
            blk = cls(b["id"], b.get("params", {}))
        except Exception as e:
            errors.append(CompileError(str(e), b["id"]))
            continue
        blk.title = b.get("label") or cls.label
        blk.nin, _ = len(cls.port_names(blk.p)[0]), None
        blk.nout = len(cls.port_names(blk.p)[1])
        blocks[b["id"]] = blk
    if errors:
        raise errors[0]

    srcmap = {bid: [None] * blk.nin for bid, blk in blocks.items()}
    edges = collections.defaultdict(set)
    for w in diagram.get("wires", []):
        (sb, sp), (db, dp) = w["from"], w["to"]
        if sb not in blocks or db not in blocks:
            continue
        if sp >= blocks[sb].nout or dp >= blocks[db].nin:
            continue  # stale wire to a port that no longer exists
        if srcmap[db][dp] is not None:
            raise CompileError("an input port has more than one wire connected", db)
        srcmap[db][dp] = (sb, sp)
        edges[sb].add(db)

    # detect loops and choose loop breakers
    breakers = set()
    for comp in _tarjan(list(blocks), edges):
        cyclic = len(comp) > 1 or (comp[0] in edges.get(comp[0], ()))
        if not cyclic:
            continue
        cand = [c for c in comp if blocks[c].can_break_loop]
        if not cand:
            names = ", ".join(blocks[c].title for c in comp[:5])
            raise CompileError(f"algebraic loop (feedback without delay) through: {names}. "
                               f"Insert an Integrator, Unit Delay or Transfer Function in the loop.", comp[0])
        breakers.update(cand)
    for b in breakers:
        blocks[b].breaker = True

    # topological order with edges into breakers removed
    indeg = {b: 0 for b in blocks}
    adj = collections.defaultdict(list)
    for s, ds in edges.items():
        for d in ds:
            if d in breakers:
                continue
            adj[s].append(d)
            indeg[d] += 1
    q = collections.deque([b for b in blocks if indeg[b] == 0])
    order = []
    while q:
        v = q.popleft()
        order.append(v)
        for d in adj[v]:
            indeg[d] -= 1
            if indeg[d] == 0:
                q.append(d)
    if len(order) != len(blocks):
        bad = [b for b in blocks if b not in order]
        raise CompileError("algebraic loop remains - add a Unit Delay to the loop", bad[0])
    return blocks, srcmap, order, breakers


class Engine:
    def __init__(self, root):
        self.root = root
        self.lock = threading.Lock()
        self.thread = None
        self.stop_evt = threading.Event()
        self.running = False
        self.blocks = {}
        self.ui_snapshot = {}
        self.msgs = collections.deque(maxlen=500)
        self.msg_seq = 0
        self.stats = {}
        self.error_block = None
        self.run_id = 0

    # ---------------------------------------------------------------- messages
    def log(self, text, level="info", block=None):
        with self.lock:
            self.msg_seq += 1
            self.msgs.append({"seq": self.msg_seq, "text": text, "level": level, "block": block,
                              "time": time.strftime("%H:%M:%S")})

    # ---------------------------------------------------------------- control
    def start(self, diagram):
        self.stop()
        settings = diagram.get("settings", {})
        mode = settings.get("mode", "control")
        fs = float(settings.get("rate", 100.0))
        duration = float(settings.get("duration", 0) or 0)
        if mode == "stream":
            N = int(settings.get("frame", 0) or 0)
            if N <= 0:
                N = max(1, int(round(fs / 20)))
            fs = min(max(fs, 10.0), 40000.0)
        else:
            N = 1
            fs = min(max(fs, 1.0), 1000.0)
        try:
            blocks, srcmap, order, breakers = compile_diagram(diagram)
        except CompileError as e:
            self.log(f"Error: {e}", "error", e.block)
            return {"ok": False, "error": str(e), "block": e.block}

        ctx = Ctx()
        ctx.fs, ctx.dt, ctx.N, ctx.mode = fs, 1.0 / fs, N, mode
        ctx.t = np.arange(N) / fs
        ctx.k = 0
        ctx.logdir = self.root + "/logs"
        ctx.log = lambda m: self.log(m)
        default_dev = None

        def resolve(dev):
            nonlocal default_dev
            if dev in (None, "", "auto"):
                if default_dev is None:
                    default_dev = hardware.default_device()
                return default_dev
            return dev
        ctx.dev = resolve

        # gather hardware requirements
        req = hardware.Requirements()
        try:
            for bid, blk in blocks.items():
                for item in blk.hw_requirements():
                    item = dict(item)
                    dev = resolve(item.pop("device", None))
                    req.add(dev, item, bid)
        except hardware.HwError as e:
            self.log(f"Error: {e}", "error", e.block)
            return {"ok": False, "error": str(e), "block": e.block}

        for blk in blocks.values():
            blk.ctx = ctx
        try:
            for bid in order:
                blocks[bid].start(ctx)
        except Exception as e:
            self._stop_blocks(blocks)
            msg = f"Error starting '{blocks[bid].title}': {e}"
            self.log(msg, "error", bid)
            return {"ok": False, "error": msg, "block": bid}

        try:
            session = hardware.Session(req, fs, N, mode, logger=lambda m: self.log(m, "warn"))
        except Exception as e:
            self._stop_blocks(blocks)
            msg = f"Hardware error: {e}"
            blk = getattr(e, "block", None)
            self.log(msg, "error", blk)
            return {"ok": False, "error": msg, "block": blk}

        with self.lock:
            self.blocks = blocks
            self.ui_snapshot = {}
            self.run_id += 1
            self.stats = {"t": 0.0, "fs": fs, "N": N, "mode": mode, "load": 0.0, "rate": 0.0,
                          "devices": req.devices(), "overruns": 0}
        self.stop_evt.clear()
        self.running = True
        devs = ", ".join(req.devices()) or "no hardware"
        self.log(f"Running ({mode} mode, {fs:g} Hz" + (f", frame {N}" if mode == "stream" else "") +
                 f") on {devs}" + (f" for {duration:g} s" if duration > 0 else ""))
        if breakers and mode == "stream" and N > 1:
            self.log("Note: diagram feedback loops are updated once per frame in Stream mode. "
                     "Use Control mode for accurate closed-loop control.", "warn")
        self.thread = threading.Thread(target=self._loop, daemon=True,
                                       args=(ctx, blocks, srcmap, order, breakers, session, duration))
        self.thread.start()
        return {"ok": True}

    def stop(self):
        if self.thread and self.thread.is_alive():
            self.stop_evt.set()
            self.thread.join(timeout=10)
        self.thread = None
        self.running = False

    def _stop_blocks(self, blocks):
        for b in blocks.values():
            try:
                b.stop()
            except Exception:
                pass

    # ---------------------------------------------------------------- loop
    def _loop(self, ctx, blocks, srcmap, order, breakers, session, duration):
        N, fs = ctx.N, ctx.fs
        frame_period = N / fs
        outs = {}
        non_break = [b for b in order if b not in breakers]
        brk = [b for b in order if b in breakers]
        ui_blocks = [b for b in order if (blocks[b].face or blocks[b].window or type(blocks[b]).__name__ == "ToFile")]
        last_ui = 0.0
        busy_acc, wall_acc, n_acc = 0.0, 0.0, 0
        rate_t0, rate_k0 = time.perf_counter(), 0
        cur = None

        def fix(v):
            a = np.asarray(v, dtype=float)
            if a.ndim == 0 or a.size == 1:
                return np.full(N, float(a.reshape(-1)[0]) if a.size else 0.0)
            if a.size != N:
                return np.resize(a, N)
            return a

        def gather(bid):
            return [None if s is None else outs[s[0]][s[1]] for s in srcmap[bid]]

        try:
            session.start()
            t_start = time.perf_counter()
            paced = session.hardware_paced()
            k = 0
            while not self.stop_evt.is_set():
                ctx.k = k
                ctx.t = (k * N + np.arange(N)) / fs
                ctx.hin, ctx.hout = {}, {}
                session.read(ctx.hin)
                t_busy0 = time.perf_counter()
                for bid in brk:
                    cur = bid
                    outs[bid] = [fix(v) for v in blocks[bid].predict(ctx)]
                for bid in non_break:
                    cur = bid
                    outs[bid] = [fix(v) for v in blocks[bid].compute(ctx, gather(bid))]
                for bid in brk:
                    cur = bid
                    blocks[bid].commit(ctx, gather(bid))
                cur = None
                session.write(ctx.hout)
                now = time.perf_counter()
                busy_acc += now - t_busy0
                n_acc += 1
                k += 1
                sim_t = k * frame_period

                if now - last_ui > 0.05:
                    snap = {}
                    for bid in ui_blocks:
                        try:
                            d = blocks[bid].ui()
                        except Exception as e:
                            d = None
                        if d is not None:
                            snap[bid] = d
                    elapsed = now - rate_t0
                    with self.lock:
                        self.ui_snapshot = snap
                        self.stats["t"] = sim_t
                        if elapsed > 0.5:
                            self.stats["rate"] = (k - rate_k0) * N / elapsed
                            self.stats["load"] = min(999.0, 100.0 * busy_acc / max(elapsed, 1e-9))
                            rate_t0, rate_k0, busy_acc = now, k, 0.0
                    last_ui = now

                if duration > 0 and sim_t >= duration - 1e-9:
                    self.log(f"Finished: reached the run duration ({duration:g} s).")
                    break
                if not paced:
                    target = t_start + sim_t
                    delay = target - time.perf_counter()
                    if delay > 0:
                        # sleep most of the time, spin the last bit for accuracy in control mode
                        if delay > 0.002:
                            time.sleep(delay - 0.0015)
                        while time.perf_counter() < target:
                            pass
                    elif delay < -0.25:
                        # cannot keep up - don't try to catch up
                        t_start += -delay
                        with self.lock:
                            self.stats["overruns"] += 1
                        if self.stats["overruns"] in (1, 10, 100):
                            self.log("Can't keep up with the requested rate - lower the sample rate.", "warn")
        except Exception as e:
            bid = cur
            name = blocks[bid].title if bid in blocks else None
            msg = str(e) or e.__class__.__name__
            if not isinstance(e, BlockError):
                tb = traceback.format_exc(limit=3)
                print(tb)
            self.log(("Error in '" + name + "': " if name else "Error: ") + msg, "error", bid)
        finally:
            session.close()
            self._stop_blocks(blocks)
            self.running = False
            self.log("Stopped.")

    # ---------------------------------------------------------------- live interaction
    def control(self, bid, value):
        blk = self.blocks.get(bid)
        if blk is not None:
            blk.control(value)

    def tune(self, bid, name, value):
        blk = self.blocks.get(bid)
        if blk is None or not self.running:
            return False
        try:
            return blk.tune(name, value)
        except Exception as e:
            self.log(f"Could not apply {name}: {e}", "warn", bid)
            return False

    def status(self, since=0):
        with self.lock:
            msgs = [m for m in self.msgs if m["seq"] > since]
            return {"running": self.running, "run_id": self.run_id, "stats": dict(self.stats),
                    "ui": self.ui_snapshot if self.running or True else {}, "msgs": msgs}
