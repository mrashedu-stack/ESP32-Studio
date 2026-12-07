import os, sys, time, subprocess, json
sys.path.insert(0, os.path.dirname(__file__))
import mockboard
p1, port1, k1 = mockboard.start(3)
env = dict(os.environ, ESP32STUDIO_EXTRA_PORTS=port1, ESP32STUDIO_PORT="8799")
srv = subprocess.Popen([sys.executable, "../server/app.py", "--no-browser"], env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
time.sleep(4)
from playwright.sync_api import sync_playwright
os.makedirs("/home/claude/shots", exist_ok=True)
errors = []
with sync_playwright() as pw:
    b = pw.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox"])
    pg = b.new_page(viewport={"width": 1500, "height": 900})
    pg.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.goto("http://127.0.0.1:8799/"); time.sleep(2)
    def load(fname):
        d = json.load(open(f"../examples/{fname}"))
        pg.evaluate("d => loadDiagram(d)", d); time.sleep(0.5)
    for fname, shot, t in [("01_function_generator_scope.json", "01_running_mock.png", 4), ("09_ultrasonic_parking.json", "09_parking.png", 3),
                           ("11_pid_rc_circuit.json", "11_pid.png", 5), ("07_servo.json", "07_servo.png", 2)]:
        load(fname); pg.keyboard.press("Control+Enter"); time.sleep(t)
        pg.screenshot(path="/home/claude/shots/" + shot)
        pg.keyboard.press("Escape"); time.sleep(1)
    pg.click("#devChip"); time.sleep(0.5); pg.screenshot(path="/home/claude/shots/boards.png")
    pg.click("#modalClose"); pg.click("#btnHelp"); time.sleep(0.5); pg.screenshot(path="/home/claude/shots/help.png"); pg.click("#modalClose")
    # palette with ESP32 blocks
    load("03_led_chaser.json"); pg.screenshot(path="/home/claude/shots/03.png")
    b.close()
srv.terminate(); out = srv.stdout.read().decode()
print(out[:1500]); print("JS errors:", errors)
p1.kill()
