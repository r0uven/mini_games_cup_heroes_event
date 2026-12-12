#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Пройти раунд до появления плашки победы и сохранить экран ДО нажатия PLAY AGAIN."""
import sys
import time

import numpy as np

import find_diff as fd

cfg = fd.load_config()
fd.reset_shift()
clicked = []

while True:
    blobs, panels, mask, cov = fd.scan_differences(cfg)
    fresh = [b for b in blobs
             if all((b["x"] - px) ** 2 + (b["y"] - py) ** 2 > cfg["click_radius"] ** 2
                    for px, py in clicked)]
    if not fresh:
        print("свободных отличий нет, сохраняю экран")
        shot = fd.grab_monitor()
        fd.imwrite_unicode("debug/win_moment.png", shot)
        # вырежем область последнего ложного блоба и окрестности панелей
        fd.imwrite_unicode("debug/win_region.png", shot[380:620, 2300:2560])
        res = fd.find_play_again(cfg, shot)
        print("кнопка:", res)
        if res and res["score"] >= cfg["button_threshold"]:
            fd.click(res["x"], res["y"])
        sys.exit(0)
    b = fresh[0]
    print("клик по", b["area"], b["x"], b["y"])
    fd.click_difference(cfg, b, panels, False)
    clicked.append((b["x"], b["y"]))
    time.sleep(0.2)
