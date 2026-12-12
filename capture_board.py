#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Быстрый захват поля: нажать PLAY AGAIN (если нужно), дождаться поля,
сохранить панели и ВСЕ кандидаты отличий (без маски/отступов)."""
import sys
import time

import cv2
import numpy as np

import find_diff as fd

cfg = fd.load_config()

# 1) если видна кнопка PLAY AGAIN -- нажать
res = fd.find_play_again(cfg)
if res and res["score"] >= cfg["button_threshold"] and res["plausible"]:
    print("нажимаю PLAY AGAIN", res["x"], res["y"])
    fd.click(res["x"], res["y"])
    time.sleep(1.2)
else:
    print("PLAY AGAIN не видна")

# 2) дождаться поля (отличия есть, покрытие маленькое)
for _ in range(40):
    if fd.click_idle_coin(cfg, context="захват"):
        fd.reset_shift()
        time.sleep(0.8)
        continue
    blobs, p, mask, cov = fd.scan_differences(cfg)
    if blobs and cov < 0.15 and max(b["area"] for b in blobs) < 40000:
        break
    time.sleep(0.4)
else:
    print("поле не появилось")
    sys.exit(1)

L, R = p["L"], p["R"]
h, w = L.shape[:2]
print(f"поле: {w}x{h}, shift={p['dx']},{p['dy']}, первичных блобов={len(blobs)}")

# 3) все кандидаты: два кадра с интервалом, AND, без маски и без отступов
p1 = fd.capture_panels(cfg)
m1 = fd.diff_mask(p1["L"], p1["R"], cfg["threshold"])
time.sleep(cfg["scan_stable_ms"] / 1000.0)
p2 = fd.capture_panels(cfg, fixed_shift=(p1["dx"], p1["dy"]))
m2 = fd.diff_mask(p2["L"], p2["R"], cfg["threshold"])
both = cv2.bitwise_and(m1, m2)
num, _lab, st, cent = cv2.connectedComponentsWithStats(both, connectivity=8)
rows = []
for i in range(1, num):
    x, y, bw, bh, area = st[i]
    if area < 25:
        continue
    rows.append((int(area), int(cent[i][0]), int(cent[i][1]), int(x), int(y), int(bw), int(bh)))
rows.sort(reverse=True)

print("все кандидаты (area, cx, cy, x, y, w, h):")
for r in rows:
    print("  ", r)

# 4) визуализация всех кандидатов на паре
vis = np.hstack([p1["L"].copy(), p1["R"].copy()])
for area, cx, cy, x, y, bw, bh in rows:
    for ox in (0, p1["L"].shape[1]):
        cv2.rectangle(vis, (x + ox, y), (x + bw + ox, y + bh), (0, 0, 255), 2)
fd.imwrite_unicode("debug/cap_pair_all.png", vis)

# 5) усиленная карта разницы, чтобы увидеть слабые отличия
d = cv2.absdiff(p1["L"], p1["R"]).max(axis=2)
heat = np.clip(d.astype(np.int32) * 4, 0, 255).astype(np.uint8)
heat = cv2.applyColorMap(heat, cv2.COLORMAP_JET)
fd.imwrite_unicode("debug/cap_heat.png", np.hstack([heat, p1["R"].copy()]))

# 6) второй проход с низким порогом: ищем пропущенные отличия
low = cv2.absdiff(p1["L"], p1["R"]).max(axis=2)
low = (low >= 16).astype(np.uint8) * 255
low = cv2.morphologyEx(low, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
low = cv2.dilate(low, np.ones((5, 5), np.uint8))
num2, _l2, st2, cent2 = cv2.connectedComponentsWithStats(low, connectivity=8)
extras = []
for i in range(1, num2):
    x, y, bw, bh, area = st2[i]
    if area < 40:
        continue
    cx, cy = cent2[i]
    near = any((cx - b[1]) ** 2 + (cy - b[2]) ** 2 < 45 ** 2 for b in rows)
    if not near:
        extras.append((int(area), int(cx), int(cy), int(x), int(y), int(bw), int(bh)))
extras.sort(reverse=True)
print("кандидаты на пропущенные отличия (порог 16):")
for e in extras:
    print("  ", e)
vis2 = np.hstack([p1["L"].copy(), p1["R"].copy()])
for area, cx, cy, x, y, bw, bh in extras:
    for ox in (0, p1["L"].shape[1]):
        cv2.rectangle(vis2, (x + ox, y), (x + bw + ox, y + bh), (255, 0, 255), 2)
fd.imwrite_unicode("debug/cap_extras.png", vis2)
fd.imwrite_unicode("debug/cap_L.png", p1["L"])
fd.imwrite_unicode("debug/cap_R.png", p1["R"])
# 7) увеличенный счётчик "N/N FOUND" (верх по центру)
shot_now = fd.grab_monitor()
counter = shot_now[95:145, 1120:1440]
counter = cv2.resize(counter, (0, 0), fx=4, fy=4, interpolation=cv2.INTER_NEAREST)
fd.imwrite_unicode("debug/cap_counter.png", counter)
print("сохранено: debug/cap_pair_all.png, cap_extras.png, cap_counter.png, cap_heat.png")

