# -*- coding: utf-8 -*-
"""Офлайн-проверка алгоритма на готовом скриншоте (без кликов)."""
import os
import sys

import cv2
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import find_diff as fd

IMG = os.path.join(fd.BASE_DIR, "Снимок экрана 2026-12-12 095939.png")

full = fd.imread_unicode(IMG)
print("screenshot:", full.shape)

gray = cv2.cvtColor(full, cv2.COLOR_BGR2GRAY)

# --- автоматический поиск границ панелей --------------------------------
bright = (gray > 120).astype(np.uint8)
rowsum = bright.sum(axis=1)
ys = np.where(rowsum > full.shape[1] * 0.2)[0]
band = bright[ys.min():ys.max()]
c = band.sum(axis=0)
wide = c > band.shape[0] * 0.5
xs = np.where(wide)[0]

gaps, run = [], None
for x in range(xs.min(), xs.max() + 1):
    if not wide[x]:
        if run is None:
            run = x
    else:
        if run is not None and x - run > 3:
            gaps.append((run, x - 1))
        run = None

top, bottom = int(ys.min()), int(ys.max())
mid = max(gaps, key=lambda g: g[1] - g[0])
left = {"left": int(xs.min()), "top": top,
        "width": mid[0] - int(xs.min()), "height": bottom - top + 1}
right = {"left": mid[1] + 1, "top": top,
         "width": int(xs.max()) - mid[1], "height": bottom - top + 1}
print("left :", left)
print("right:", right)


def fake_grab(region):
    x, y, w, h = region["left"], region["top"], region["width"], region["height"]
    return full[y:y + h, x:x + w].copy()


fd.grab = fake_grab

cfg = fd.load_config()
cfg.update(left=left, right=right)

blobs, panels, mask, coverage = fd.scan_differences(cfg, debug=True)
print("shift:", panels["dx"], panels["dy"], "coverage:", round(coverage, 4))
print("blobs:", len(blobs))
for b in blobs:
    print(f"  x={b['x']:4d} y={b['y']:4d} area={b['area']:5d} box={b['box']}")

vis = full.copy()
for b in blobs:
    sx = left["left"] + b["x"]
    sy = left["top"] + b["y"]
    cv2.circle(vis, (sx, sy), 20, (0, 0, 255), 3)
    cv2.drawMarker(vis, (sx, sy), (0, 0, 255), cv2.MARKER_CROSS, 24, 2)
os.makedirs(fd.DEBUG_DIR, exist_ok=True)
cv2.imwrite(os.path.join(fd.DEBUG_DIR, "offline_result.png"), vis)
print("saved debug/offline_result.png")
