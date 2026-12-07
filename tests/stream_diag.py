import os, sys, time
sys.path.insert(0, "../server")
import mockboard, numpy as np
p1, port1, k1 = mockboard.start(3)
os.environ["ESP32STUDIO_EXTRA_PORTS"] = port1
import hardware
hardware.list_devices(refresh=True)
b = hardware.find_board(port1)
for fs, N in ((2000, 100), (5000, 250), (10000, 500)):
    items = [{"kind": "dac", "pin": 25, "block": "a"}, {"kind": "adc", "pin": 34, "block": "b"}]
    sb = hardware.SerialBoard(port1, b, items, fs, N, "stream")
    flags = []
    orig = sb._decode
    sb._decode = lambda f, n, nai, fl, ns, hin: (flags.append(fl), orig(f, n, nai, fl, ns, hin))
    sb.start(); t0 = time.time(); k = 0
    while time.time() - t0 < 4:
        hin = {}; sb.read(hin)
        sb.write({(port1, "dac", 25): 1.6 + np.sin(2 * np.pi * 50 * (k * N + np.arange(N)) / fs)}); k += 1
    el = time.time() - t0
    sb.close()
    f = np.array(flags)
    print(f"fs={fs} N={N}: frames={len(f)} rate={len(f)*N/el:.0f}  overrun frames={np.sum(f & 2 > 0)}  dac underrun frames={np.sum(f & 4 > 0)}  ovr idx={[i for i,x in enumerate(f) if x & 2][:8]} und idx={[i for i,x in enumerate(f) if x & 4][:8]}")
p1.kill()
