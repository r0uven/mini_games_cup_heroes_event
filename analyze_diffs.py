#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Проверка стабильности отличий: 2 кадра через 130 мс и третий через 1.5 с.
Реальные отличия есть во всех трёх; анимация (спрайты) -- только в первых двух."""
import sys
import time

import cv2
import numpy as np

import find_diff as fd

cfg = fd.load_config()


def mask_of(p):
    return fd.diff_mask(p["L"], p["R"], cfg["threshold"])


def blobs_of(mask, min_area=60):
    num, _l, st, cent = cv2.connectedComponentsWithStats(mask, connectivity=8)
    out = []
    for i in range(1, num):
        x, y, bw, bh, area = st[i]
        if area < min_area:
            continue
        out.append((int(area), int(cent[i][0]), int(cent[i][1])))
    out.sort(reverse=True)
    return out


# --- обеспечить наличие поля ---
res = fd.find_play_again(cfg)
if res and res["score"] >= cfg["button_threshold"] and res["plausible"]:
    print("нажимаю PLAY AGAIN", res["x"], res["y"])
    fd.click(res["x"], res["y"])
    time.sleep(1.2)
for _ in range(40):
    if fd.click_idle_coin(cfg, context="анализ"):
        fd.reset_shift()
        time.sleep(0.8)
        continue
    blobs, _p, _m, cov = fd.scan_differences(cfg)
    if blobs and cov < 0.15 and max(b["area"] for b in blobs) < 40000:
        break
    time.sleep(0.4)
else:
    print("поле не появилось")
    sys.exit(1)

fd.reset_shift()
p1 = fd.capture_panels(cfg)
m1 = mask_of(p1)
t0 = time.time()
time.sleep(cfg["scan_stable_ms"] / 1000.0)
p2 = fd.capture_panels(cfg, fixed_shift=(p1["dx"], p1["dy"]))
m2 = mask_of(p2)
print(f"два кадра за {time.time() - t0:.2f} c")
time.sleep(1.5)
p3 = fd.capture_panels(cfg, fixed_shift=(p1["dx"], p1["dy"]))
m3 = mask_of(p3)

both = cv2.bitwise_and(m1, m2)
all3 = cv2.bitwise_and(both, m3)
b2 = blobs_of(both)
b3 = blobs_of(all3)
print(f"2 кадра (130 мс): {len(b2)} блобов")
for b in b2:
    print("  ", b)
print(f"3 кадра (+1.5 c): {len(b3)} блобов")
for b in b3:
    print("  ", b)

fd.imwrite_unicode("debug/stable_all.png", all3)
fd.imwrite_unicode("debug/analyze_pair.png", np.hstack([p1["L"], p1["R"]]))
print("saved debug/stable_all.png, analyze_pair.png")
