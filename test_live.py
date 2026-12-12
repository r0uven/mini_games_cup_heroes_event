# -*- coding: utf-8 -*-
"""
Живой тест: нажать PLAY AGAIN, дождаться поля и пройти раунд по-настоящему.
Области панелей берутся из уже проверенной геометрии (2560x1440).
"""
import os
import sys
import time

import cv2
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import find_diff as fd

cfg = fd.load_config()
os.makedirs(fd.DEBUG_DIR, exist_ok=True)

LEFT = {"left": 11, "top": 301, "width": 1263, "height": 946}
RIGHT = {"left": 1286, "top": 301, "width": 1263, "height": 946}


def grab(tag):
    img = fd.grab_monitor()
    if tag:
        fd.imwrite_unicode(os.path.join(fd.DEBUG_DIR, tag), img)
    return img


def looks_like_board(img):
    """Проверка, что на экране поле: в областях есть отличия и нет сплошной плашки."""
    fd.grab = lambda r, _i=img: _i[r["top"]:r["top"] + r["height"],
                                     r["left"]:r["left"] + r["width"]].copy()
    fd.reset_shift()
    blobs, p, _m, cov = fd.scan_differences(cfg)
    return blobs, cov


print("=== 1. Ищем кнопку PLAY AGAIN ===")
img = grab("live_1_win_before.png")
res = fd.find_play_again(cfg, img)
print("   ", res)
if not res or res["score"] < cfg["button_threshold"] or not res["plausible"]:
    print("!! кнопка не найдена -- стоп")
    sys.exit(1)

print(f"=== 2. Нажимаем PLAY AGAIN в ({res['x']}, {res['y']}) ===")
fd.click(res["x"], res["y"])
t_click = time.time()

print("=== 3. Ждём поле ===")
cfg["left"], cfg["right"] = LEFT, RIGHT
cfg["button_scale_hint"] = round(res["scale"], 3)
fd.save_config(cfg)

blobs = []
end = time.time() + 15
while time.time() < end:
    time.sleep(0.4)
    img = grab(None)
    blobs, cov = looks_like_board(img)
    if 1 <= len(blobs) <= 12 and cov < 0.15:
        time.sleep(0.25)
        img2 = grab(None)
        blobs2, cov2 = looks_like_board(img2)
        if len(blobs2) >= 1 and cov2 < 0.15:
            blobs, img = blobs2, img2
            break
    blobs = []

if not blobs:
    print("!! поле не распознано -- стоп")
    sys.exit(1)
print("   поле на экране через %.1f c, отличий: %d, покрытие %.1f%%"
      % (time.time() - t_click, len(blobs), cov * 100))

# вернём настоящий захват экрана
import mss
fd.grab = lambda r: np.asarray(fd._sct.grab(r))[:, :, :3].copy()

fd.reset_shift()
blobs, p, _m, cov = fd.scan_differences(cfg)
print("   контрольный скан: отличий %d, сдвиг %s" % (len(blobs), (p["dx"], p["dy"])))
for b in blobs:
    print(f"     x={b['x']:4d} y={b['y']:4d} площадь={b['area']}")

vis = img.copy()
for r in (LEFT, RIGHT):
    cv2.rectangle(vis, (r["left"], r["top"]),
                  (r["left"] + r["width"], r["top"] + r["height"]), (0, 255, 0), 2)
for b in blobs:
    cv2.drawMarker(vis, (LEFT["left"] + b["x"], LEFT["top"] + b["y"]),
                   (0, 0, 255), cv2.MARKER_CROSS, 40, 3)
fd.imwrite_unicode(os.path.join(fd.DEBUG_DIR, "live_2_board.png"), vis)

if not blobs:
    print("!! отличия не найдены -- стоп")
    sys.exit(1)

# --- обёртки для скриншотов по ходу игры --------------------------------
scan_calls = {"n": 0}
orig_scan = fd.scan_differences
orig_click = fd.click


def scan_wrap(*a, **kw):
    res_scan = orig_scan(*a, **kw)
    scan_calls["n"] += 1
    if scan_calls["n"] in (2, 6, 10):
        fd.imwrite_unicode(os.path.join(fd.DEBUG_DIR, f"live_scan_{scan_calls['n']}.png"),
                           fd.grab_monitor())
    return res_scan


clicks = {"n": 0}


def click_wrap(x, y):
    clicks["n"] += 1
    print(f"   [реальный клик #{clicks['n']}] ({x}, {y})")
    return orig_click(x, y)


fd.scan_differences = scan_wrap
fd.click = click_wrap
fd.save_config = lambda c: None

print("=== 4. Играем раунд ===")
t0 = time.time()
ok = fd.play_round(cfg)
dt = time.time() - t0
fd.scan_differences = orig_scan
fd.click = orig_click

print(f"=== раунд: {ok}, время {dt:.1f} c, кликов {clicks['n']} ===")
time.sleep(0.6)
after = grab("live_3_after_round.png")
print("после нажатия PLAY AGAIN:", fd.find_play_again(cfg, after))
