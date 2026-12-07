import os, sys, time, json, glob
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "server"))
import mockboard
p1, port1, k1 = mockboard.start(int(os.environ.get("CORE", "3")))
os.environ["ESP32STUDIO_EXTRA_PORTS"] = port1
import hardware
from engine import Engine
os.makedirs('/tmp/es/logs', exist_ok=True)
hardware.list_devices(refresh=True)
print("default board:", hardware.default_device())
E = Engine('/tmp/es'); bad = 0
for f in sorted(glob.glob(os.path.join(os.path.dirname(__file__), '../examples/*.json'))):
    d = json.load(open(f))
    r = E.start(d); time.sleep(1.5); s = E.status()
    errs = [m['text'] for m in s['msgs'] if m['level'] in ('error', 'warn')]
    ui = {k: round(v['value'], 3) for k, v in s['ui'].items() if isinstance(v, dict) and isinstance(v.get('value'), float)}
    ok = r['ok'] and s['running'] and not errs
    print(os.path.basename(f), 'OK' if ok else 'FAIL', r if not r['ok'] else '', errs, ui, round(s['stats'].get('rate', 0)))
    bad += not ok
    E.stop(); E.msgs.clear()
print('failing:', bad)
p1.kill()
