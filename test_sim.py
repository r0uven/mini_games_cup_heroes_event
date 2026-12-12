# -*- coding: utf-8 -*-
"""
Симуляция полного прохода игры на реальных скриншотах (без кликов по экрану).

Используется:
  * "Снимок экрана 2026-12-12 095939.png" -- поле с 6 отличиями,
  * "debug/screen_now.png"                 -- экран победы с кнопкой PLAY AGAIN.

Скрипт подменяет захват экрана и клики, эмулирует реакцию игры
(появление кружков "найдено", победу, нажатие PLAY AGAIN) и проверяет,
что find_diff.py проходит раунд целиком.
"""

import os
import sys
import time

import cv2
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import find_diff as fd

BOARD_IMG = os.path.join(fd.BASE_DIR, "Снимок экрана 2026-12-12 095939.png")
WIN_IMG = os.path.join(fd.BASE_DIR, "testdata", "win_screen.png")

left_r = {"left": 11, "top": 301, "width": 1263, "height": 946}
right_r = {"left": 1286, "top": 301, "width": 1263, "height": 946}
BTN = (1250, 550, 260, 130)  # x, y, w, h -- зона кнопки PLAY AGAIN на экране победы

board = fd.imread_unicode(BOARD_IMG)
win = fd.imread_unicode(WIN_IMG)

state = {
    "img": board.copy(),
    "screen": "board",
    "found": 0,
    "found_points": [],
    "mistakes": 0,
    "button_presses": 0,
    "round_time": time.time(),
}

# --- узнаём эталонные координаты отличий (они же вход для симуляции) ------
def raw_grab(region):
    x, y, w, h = region["left"], region["top"], region["width"], region["height"]
    return state["img"][y:y + h, x:x + w].copy()


fd.grab = raw_grab
cfg0 = fd.load_config()
cfg0.update(left=left_r, right=right_r)
gt, _p, _m, _c = fd.scan_differences(cfg0)
truth = [(b["x"], b["y"]) for b in gt]
print("эталонные отличия:", truth)
assert len(truth) >= 5, "алгоритм не нашёл отличия на эталоне"


def draw_found(img, u, v):
    """Отметка "найдено" на обеих панелях (как в игре)."""
    for origin in (left_r, right_r):
        cx = origin["left"] + u
        cy = origin["top"] + v
        cv2.circle(img, (cx, cy), 30, (40, 40, 200), 4)
        cv2.circle(img, (cx, cy), 34, (255, 255, 255), 2)


def sim_click(x, y):
    if state["screen"] == "board":
        for side, r in (("left", left_r), ("right", right_r)):
            if r["left"] <= x < r["left"] + r["width"] and \
               r["top"] <= y < r["top"] + r["height"]:
                u, v = x - r["left"], y - r["top"]
                best, bd = None, 1e9
                for tx, ty in truth:
                    d = (tx - u) ** 2 + (ty - v) ** 2
                    if d < bd:
                        best, bd = (tx, ty), d
                if bd <= 45 ** 2:
                    if best not in state["found_points"]:
                        state["found_points"].append(best)
                        state["found"] += 1
                        draw_found(state["img"], *best)
                        print(f"      [игра] найдено {state['found']}/6")
                        if state["found"] >= 6:
                            state["screen"] = "win"
                            state["img"] = win.copy()
                            state["round_time"] = time.time()
                            print("      [игра] победа! показан экран PLAY AGAIN")
                    return
                print(f"      [игра] ПРОМАХ ({u},{v}), mistakes={state['mistakes'] + 1}")
                state["mistakes"] += 1
                return
    elif state["screen"] == "win":
        bx, by, bw, bh = BTN
        if bx <= x <= bx + bw and by <= y <= by + bh:
            state["button_presses"] += 1
            print(f"      [игра] PLAY AGAIN нажата (всего {state['button_presses']})")
            state["screen"] = "board"
            state["img"] = board.copy()
            state["found"] = 0
            state["found_points"] = []
            state["round_time"] = time.time()
            return
        print(f"      [игра] клик мимо кнопки: ({x},{y})")


fd.click = sim_click
fd.grab_monitor = lambda index=1: state["img"].copy()
fd.save_config = lambda cfg: None   # не трогаем настоящий config.json
fd.reset_shift()

cfg = fd.load_config()
cfg.update(left=left_r, right=right_r, button_threshold=0.6,
           button_scales=[0.7, 2.0, 0.05], button_min_width=120,
           click_pause=0.05, scan_stable_ms=60, empty_scans_to_finish=2,
           button_wait=5.0)

os.makedirs(fd.DEBUG_DIR, exist_ok=True)
rounds = int(sys.argv[1]) if len(sys.argv) > 1 else 1
t0 = time.time()
results = []
for i in range(rounds):
    print(f"\n########## РАУНД {i + 1}/{rounds} ##########")
    results.append(fd.play_round(cfg, dry_run=False))
    if i + 1 < rounds:
        fd.wait_for_board(cfg, timeout=10)
dt = time.time() - t0

print("\n----- РЕЗУЛЬТАТ -----")
print("раунды завершены:", results)
print("нажатий PLAY AGAIN:", state["button_presses"])
print("промахов:", state["mistakes"])
print("время: %.1f c" % dt)
