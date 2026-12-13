#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Автоматический поиск отличий в игре "Spot the Difference".

Что делает скрипт:
  1. Делает скриншоты двух областей (левая и правая картинка).
  2. Ищет отличия между ними (только стабильные -- мигающие анимации отсекаются).
  3. Кликает по каждому найденному отличию.
  4. Когда все отличия прокликаны -- находит на экране кнопку "PLAY AGAIN"
     и нажимает её.

Быстрый старт:
  python find_diff.py --calibrate      # один раз выделить мышкой две области
  python find_diff.py                  # пройти один раунд и нажать PLAY AGAIN
  python find_diff.py --loop 5         # пройти 5 раундов подряд
  python find_diff.py --loop 0         # бесконечно
  python find_diff.py --dry-run        # ничего не кликать, только показать цели в консоли
  python find_diff.py --test-button    # проверить, видна ли сейчас кнопка PLAY AGAIN

Прервать работу в любой момент -- клавиша ESC (или Ctrl+C в консоли).
"""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import sys
import time

import cv2
import numpy as np
import mss

try:  # чтобы кириллица в консоли не превращалась в кракозябры
    sys.stdout.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

# --- DPI awareness: координаты мыши и скриншоты должны совпадать ------------
if os.name == "nt":
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # per-monitor DPI aware
    except Exception:
        ctypes.windll.user32.SetProcessDPIAware()

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(BASE_DIR, "config.json")
DEBUG_DIR = os.path.join(BASE_DIR, "debug")
DEFAULT_BUTTON_TEMPLATE = os.path.join(
    BASE_DIR, "Снимок экрана 2026-12-12 100751.png"
)

_deadline = None  # абсолютное время остановки (time.time) или None


class StopRequested(Exception):
    """Пользователь нажал ESC -- немедленно прекратить работу."""


def check_stop() -> None:
    """Бросает StopRequested, если нажат ESC. Вызывать в циклах как можно чаще."""
    if esc_pressed():
        raise StopRequested()


def deadline_hit() -> bool:
    return _deadline is not None and time.time() >= _deadline


def debug_png(prefix: str) -> str:
    """Путь к отладочному скриншоту с отметкой времени."""
    os.makedirs(DEBUG_DIR, exist_ok=True)
    return os.path.join(DEBUG_DIR, f"{prefix}_{time.strftime('%Y%m%d_%H%M%S')}.png")

DEFAULTS = {
    # области экрана; заполняются командой --calibrate
    "left": None,   # {"left": x, "top": y, "width": w, "height": h}
    "right": None,
    "click_side": "right",        # по какой картинке кликать: "left" или "right"
    "threshold": 30,              # порог разницы цвета (0..255)
    "margin": 16,                 # отступ от краёв панели, px
    "min_area": 60,               # минимальная площадь отличия, px
    "merge_dist": 28,             # склеивать центроиды ближе этого, px
    "click_radius": 40,           # не кликать повторно ближе этого к прошлому клику
    "scan_stable_ms": 130,        # интервал между двумя кадрами проверки
    "scan_settle_ms": 500,        # третий кадр -- отсекает медленные анимации
    "empty_scans_to_finish": 2,   # сколько пустых сканов подряд = раунд пройден
    "max_clicks_per_round": 14,   # защита от "бесконечных" кликов
    "click_pause": 0.4,           # пауза после клика, сек
    "button_template": os.path.basename(DEFAULT_BUTTON_TEMPLATE),
    "button_threshold": 0.60,     # порог совпадения шаблона кнопки
    "button_min_width": 120,      # минимальная ширина найденной кнопки, px
    "button_scales": [0.7, 2.0, 0.05],  # мин, макс, шаг масштаба шаблона
    "button_wait": 20.0,          # сколько ждать появления PLAY AGAIN, сек
    "button_point": None,         # запасная точка кнопки [x, y]
    "rounds": 1,                  # 0 = бесконечно
}


# --------------------------------------------------------------------------
# конфиг
# --------------------------------------------------------------------------
def load_config() -> dict:
    cfg = dict(DEFAULTS)
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
            cfg.update(data)
        except Exception as e:
            print(f"[config] не удалось прочитать {CONFIG_PATH}: {e}")
    return cfg


def save_config(cfg: dict) -> None:
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)


# --------------------------------------------------------------------------
# захват экрана / мышь / клавиатура
# --------------------------------------------------------------------------
_sct = mss.MSS() if hasattr(mss, "MSS") else mss.mss()


def imread_unicode(path: str):
    """cv2.imread, который понимает кириллицу в пути (Windows)."""
    try:
        data = np.fromfile(path, dtype=np.uint8)
    except OSError:
        return None
    if data.size == 0:
        return None
    return cv2.imdecode(data, cv2.IMREAD_COLOR)


class _Tee:
    """Дублирует вывод в консоль и в файл."""

    def __init__(self, *streams):
        self.streams = streams

    def write(self, s):
        for st in self.streams:
            try:
                st.write(s)
            except Exception:
                pass
        return len(s)

    def flush(self):
        for st in self.streams:
            try:
                st.flush()
            except Exception:
                pass

    def isatty(self):
        return False


def imwrite_unicode(path: str, img: np.ndarray) -> None:
    ext = os.path.splitext(path)[1] or ".png"
    ok, buf = cv2.imencode(ext, img)
    if ok:
        buf.tofile(path)


def grab(region: dict) -> np.ndarray:
    """BGR-кадр указанной области экрана."""
    shot = _sct.grab(region)
    return np.asarray(shot)[:, :, :3].copy()


def grab_monitor(index: int = 1) -> np.ndarray:
    return grab(_sct.monitors[index])


def click(x: int, y: int) -> None:
    user32 = ctypes.windll.user32
    user32.SetCursorPos(int(x), int(y))
    time.sleep(0.05)
    user32.mouse_event(0x0002, 0, 0, 0, 0)  # left down
    time.sleep(0.04)
    user32.mouse_event(0x0004, 0, 0, 0, 0)  # left up


def esc_pressed() -> bool:
    """ESC нажат (0x8000) или был нажат с прошлого опроса (0x0001 -- ловит короткое нажатие)."""
    state = ctypes.windll.user32.GetAsyncKeyState(0x1B)
    return bool(state & 0x8000) or bool(state & 0x0001)


# --------------------------------------------------------------------------
# выравнивание двух панелей
# --------------------------------------------------------------------------
def _shift_score(a: np.ndarray, b: np.ndarray, dx: int, dy: int) -> float:
    """Средняя разница a и b, если b сдвинут на (dx, dy)."""
    h, w = a.shape[:2]
    if abs(dx) >= w or abs(dy) >= h:
        return float("inf")
    ax0, ay0 = max(0, dx), max(0, dy)
    bx0, by0 = max(0, -dx), max(0, -dy)
    ww, hh = w - abs(dx), h - abs(dy)
    d = cv2.absdiff(a[ay0:ay0 + hh, ax0:ax0 + ww],
                    b[by0:by0 + hh, bx0:bx0 + ww])
    return float(d.mean())


def _best_shift(a: np.ndarray, b: np.ndarray, max_shift: int):
    best = (float("inf"), 0, 0)
    for dy in range(-max_shift, max_shift + 1):
        for dx in range(-max_shift, max_shift + 1):
            s = _shift_score(a, b, dx, dy)
            if s < best[0]:
                best = (s, dx, dy)
    return best[1], best[2]


def estimate_shift(left: np.ndarray, right: np.ndarray, max_shift: int = 16):
    """Грубый поиск на уменьшенной копии, затем уточнение по средней полосе."""
    gl = cv2.cvtColor(left, cv2.COLOR_BGR2GRAY)
    gr = cv2.cvtColor(right, cv2.COLOR_BGR2GRAY)
    f = 4
    sl = cv2.resize(gl, (0, 0), fx=1 / f, fy=1 / f, interpolation=cv2.INTER_AREA)
    sr = cv2.resize(gr, (0, 0), fx=1 / f, fy=1 / f, interpolation=cv2.INTER_AREA)
    cdx, cdy = _best_shift(sl, sr, max(1, max_shift // f))
    dx, dy = cdx * f, cdy * f

    h = gl.shape[0]
    band_a = gl[h // 8: h // 8 + max(60, h // 6)]
    band_b = gr[h // 8: h // 8 + max(60, h // 6)]
    best = (float("inf"), dx, dy)
    for ddy in range(-4, 5):
        for ddx in range(-4, 5):
            s = _shift_score(band_a, band_b, dx + ddx, dy + ddy)
            if s < best[0]:
                best = (s, dx + ddx, dy + ddy)
    return best[1], best[2]


def crop_pair(left: np.ndarray, right: np.ndarray, dx: int, dy: int):
    """Пересекающаяся часть двух кадров при сдвиге right на (dx, dy)."""
    h, w = left.shape[:2]
    ax0, ay0 = max(0, dx), max(0, dy)
    bx0, by0 = max(0, -dx), max(0, -dy)
    ww, hh = w - abs(dx), h - abs(dy)
    L = left[ay0:ay0 + hh, ax0:ax0 + ww]
    R = right[by0:by0 + hh, bx0:bx0 + ww]
    return L, R, (ax0, ay0), (bx0, by0)


def diff_mask(left: np.ndarray, right: np.ndarray, threshold: int) -> np.ndarray:
    d = cv2.absdiff(left, right).max(axis=2)
    mask = (d >= threshold).astype(np.uint8) * 255
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    mask = cv2.dilate(mask, np.ones((5, 5), np.uint8), iterations=1)
    return mask


# --------------------------------------------------------------------------
# поиск отличий
# --------------------------------------------------------------------------
_shift_cache = {"value": None}


def reset_shift() -> None:
    _shift_cache["value"] = None


def capture_panels(cfg: dict, fixed_shift=None):
    left_img = grab(cfg["left"])
    right_img = grab(cfg["right"])
    shift = fixed_shift or _shift_cache["value"]
    if shift is None:
        shift = estimate_shift(left_img, right_img)
        _shift_cache["value"] = shift
    dx, dy = shift
    L, R, offL, offR = crop_pair(left_img, right_img, dx, dy)
    return {"L": L, "R": R, "offL": offL, "offR": offR, "dx": dx, "dy": dy}


def scan_differences(cfg: dict, debug: bool = False):
    """
    Возвращает (blobs, panels, stable_mask, coverage).

    blobs -- отличия в координатах ЛЕВОЙ панели:
        [{"x":cx, "y":cy, "area":..., "box":(x,y,w,h)}, ...]
    coverage -- доля пикселей с отличиями (для обнаружения смены экрана).
    """
    p1 = capture_panels(cfg)
    m1 = diff_mask(p1["L"], p1["R"], cfg["threshold"])
    time.sleep(cfg["scan_stable_ms"] / 1000.0)
    p2 = capture_panels(cfg, fixed_shift=(p1["dx"], p1["dy"]))
    m2 = diff_mask(p2["L"], p2["R"], cfg["threshold"])

    both = cv2.bitwise_and(m1, m2)
    settle = int(cfg.get("scan_settle_ms") or 0)
    if settle > 0:
        time.sleep(settle / 1000.0)
        p3 = capture_panels(cfg, fixed_shift=(p1["dx"], p1["dy"]))
        m3 = diff_mask(p3["L"], p3["R"], cfg["threshold"])
        both = cv2.bitwise_and(both, m3)
    h, w = both.shape[:2]
    coverage = float((both > 0).mean())

    # маска служебной надписи в левом верхнем углу панели
    cv2.rectangle(both, (0, 0), (int(w * 0.14), int(h * 0.04)), 0, thickness=-1)

    num, labels, stats, centroids = cv2.connectedComponentsWithStats(both, connectivity=8)
    blobs = []
    max_area = 0.12 * w * h  # слишком большие "отличия" -- это смена экрана
    for i in range(1, num):
        x, y, bw, bh, area = stats[i]
        if area < cfg["min_area"] or area > max_area:
            continue
        # отличия могут касаться края панели (например, бамбук у нижней
        # кромки), поэтому клик просто зажимается внутрь панели
        if min(bw, bh) < 5:  # тонкие линии -- дрожание краёв
            continue
        cx, cy = centroids[i]
        blobs.append({
            "x": int(cx) + p1["offL"][0],
            "y": int(cy) + p1["offL"][1],
            "area": int(area),
            "box": (int(x), int(y), int(bw), int(bh)),
        })

    blobs.sort(key=lambda b: b["area"], reverse=True)

    merged = []
    for b in blobs:
        for m in merged:
            if (b["x"] - m["x"]) ** 2 + (b["y"] - m["y"]) ** 2 <= cfg["merge_dist"] ** 2:
                m["area"] = max(m["area"], b["area"])
                break
        else:
            merged.append(b)

    if debug and merged:
        vis = cv2.cvtColor(both, cv2.COLOR_GRAY2BGR)
        for b in merged:
            bx, by, bw, bh = b["box"]
            cv2.rectangle(vis, (bx, by), (bx + bw, by + bh), (0, 0, 255), 2)
        os.makedirs(DEBUG_DIR, exist_ok=True)
        imwrite_unicode(os.path.join(DEBUG_DIR, "mask.png"), vis)
        imwrite_unicode(os.path.join(DEBUG_DIR, "pair.png"),
                        np.hstack([p1["L"], p1["R"]]))

    return merged, p1, both, coverage


# --------------------------------------------------------------------------
# поиск кнопки PLAY AGAIN
# --------------------------------------------------------------------------
def green_mask(img: np.ndarray) -> np.ndarray:
    """Маска "зелёных" пикселей -- по ней ищем зелёную кнопку PLAY AGAIN."""
    b, g, r = cv2.split(img.astype(np.float32))
    m = (g > 90) & (g > b * 1.25) & (g > r * 1.25)
    return m.astype(np.uint8) * 255


_template_cache: dict = {}


def button_template(cfg: dict):
    """Шаблон кнопки, обрезанный ровно по зелёной области."""
    path = cfg["button_template"]
    if not os.path.isabs(path):
        path = os.path.join(BASE_DIR, path)
    if not os.path.exists(path):
        print(f"[кнопка] шаблон не найден: {path}")
        return None, None
    if path in _template_cache:
        return _template_cache[path]

    img = imread_unicode(path)
    if img is None:
        print(f"[кнопка] не удалось прочитать шаблон: {path}")
        return None, None

    mask = green_mask(img)
    ys, xs = np.where(mask > 0)
    if len(xs) == 0:
        print("[кнопка] на шаблоне нет зелёной области")
        return None, None

    pad = 4
    x0 = max(0, int(xs.min()) - pad)
    x1 = min(img.shape[1], int(xs.max()) + pad + 1)
    y0 = max(0, int(ys.min()) - pad)
    y1 = min(img.shape[0], int(ys.max()) + pad + 1)
    crop = img[y0:y1, x0:x1]
    cmask = green_mask(crop)

    _template_cache[path] = (crop, cmask)
    print(f"[кнопка] шаблон: {crop.shape[1]}x{crop.shape[0]} px, "
          f"зелёного {float((cmask > 0).mean()) * 100:.0f}%")
    return crop, cmask


def match_button(shot: np.ndarray, tpl_mask: np.ndarray, scales, min_width: int):
    """Мультимасштабный поиск по зелёной маске. Возвращает (score, cx, cy, scale, box)."""
    smin, smax, step = scales
    gs = green_mask(shot)
    best = (0.0, 0, 0, 1.0, None)
    s = smin
    while s <= smax + 1e-9:
        tw = max(8, int(round(tpl_mask.shape[1] * s)))
        th = max(8, int(round(tpl_mask.shape[0] * s)))
        if tw < min_width or tw >= shot.shape[1] or th >= shot.shape[0]:
            s += step
            continue
        t = cv2.resize(tpl_mask, (tw, th), interpolation=cv2.INTER_AREA)
        if t.max() == 0:
            s += step
            continue
        res = cv2.matchTemplate(gs, t, cv2.TM_CCOEFF_NORMED)
        _, mx, _, loc = cv2.minMaxLoc(res)
        if mx > best[0]:
            best = (float(mx), loc[0] + tw // 2, loc[1] + th // 2, s,
                    (loc[0], loc[1], tw, th))
        s += step
    return best


def find_play_again(cfg: dict, shot: np.ndarray | None = None):
    crop, cmask = button_template(cfg)
    if crop is None:
        return None
    if shot is None:
        shot = grab_monitor()

    min_w = cfg["button_min_width"]
    hint = cfg.get("button_scale_hint")

    def attempt(scales):
        return match_button(shot, cmask, scales, min_w)

    if hint:
        res = attempt([max(0.4, hint - 0.08), min(2.2, hint + 0.08), 0.04])
        if res[0] >= cfg["button_threshold"]:
            score, cx, cy, sc, box = res
            return _button_result(shot, cmask, score, cx, cy, sc, box)

    s_min, s_max, s_step = cfg["button_scales"]
    coarse = attempt([s_min, s_max, max(0.15, s_step * 3)])
    score, cx, cy, sc, box = coarse
    if score >= cfg["button_threshold"] * 0.9:
        fine = attempt([max(s_min, sc - 0.16), min(s_max, sc + 0.16), s_step])
        if fine[0] > score:
            score, cx, cy, sc, box = fine
    return _button_result(shot, cmask, score, cx, cy, sc, box)


def _button_result(shot, cmask, score, cx, cy, sc, box):
    if box is None:
        return None
    x, y, w, h = box
    gs = green_mask(shot[y:y + h, x:x + w])
    green_frac = float((gs > 0).mean())
    expected = float((cmask > 0).mean())
    plausible = green_frac >= max(0.35, expected * 0.55)
    return {
        "score": score, "x": cx, "y": cy, "scale": sc,
        "green_frac": green_frac, "plausible": plausible,
    }


# --------------------------------------------------------------------------
# оверлей простоя: "Still there? Tap the moving coin to keep playing."
# --------------------------------------------------------------------------
def gold_mask(img: np.ndarray) -> np.ndarray:
    """Маска золотых пикселей (монетка)."""
    b, g, r = cv2.split(img.astype(np.float32))
    m = (r > 140) & (g > 110) & (b < 110) & (r > b * 1.5) & (g > b * 1.25)
    return m.astype(np.uint8) * 255


def purple_fraction(img: np.ndarray, box, pad: int = 40) -> float:
    """Доля фиолетового фона вокруг монетки (фон модального окна простоя)."""
    x, y, w, h = box
    x0 = max(0, x - pad)
    y0 = max(0, y - pad)
    x1 = min(img.shape[1], x + w + pad)
    y1 = min(img.shape[0], y + h + pad)
    crop = img[y0:y1, x0:x1].astype(np.float32)
    b, g, r = cv2.split(crop)
    m = (b > 60) & (b < 170) & (g < 80) & ((b - g) > 35) & ((r - g) > 5)
    return float(m.mean())


def purple_modal_box(img: np.ndarray):
    """
    Ищет сплошной фиолетовый прямоугольник модального окна по центру экрана
    (победа/проигрыш/простой/«Counting your coins...»).
    Возвращает {"x","y","w","h","cx","cy","score"} или None.
    """
    c = img.astype(np.float32)
    b, g, r = cv2.split(c)
    m = ((b > 75) & (b < 140) & (g < 60) & ((b - g) > 40)
         & ((r - g) > 8) & ((r - b) < 20)).astype(np.uint8)
    num, _lab, st, cent = cv2.connectedComponentsWithStats(m, connectivity=8)
    h_img, w_img = img.shape[:2]
    best = None
    for i in range(1, num):
        x, y, w, h, area = st[i]
        if area < 20000 or w < 180:
            continue
        fill = area / float(w * h)
        if fill < 0.6:
            continue
        cx, cy = cent[i]
        if abs(cx / w_img - 0.5) > 0.12 or cy / h_img > 0.5:
            continue
        score = area * fill
        if best is None or score > best["score"]:
            best = {"score": score, "x": int(x), "y": int(y),
                    "w": int(w), "h": int(h),
                    "cx": int(cx), "cy": int(cy)}
    return best


def modal_visible(cfg: dict, shot: np.ndarray | None = None) -> bool:
    """Виден ли фиолетовый модальный блок (победа/проигрыш/простой/отправка)."""
    if shot is None:
        shot = grab_monitor()
    return purple_modal_box(shot) is not None


def find_send_result(shot: np.ndarray | None = None):
    """
    Жёлтая кнопка действия в модалке: SEND RESULT (ошибка отправки)
    или TRY AGAIN (оверлей простоя без монетки). Возвращает центр или None.
    """
    if shot is None:
        shot = grab_monitor()
    c = shot.astype(np.float32)
    b, g, r = cv2.split(c)
    m = ((r > 180) & (g > 130) & (b < 130) & (r > b * 1.8)).astype(np.uint8)
    num, _lab, st, cent = cv2.connectedComponentsWithStats(m, connectivity=8)
    h_img, w_img = shot.shape[:2]
    best = None
    for i in range(1, num):
        x, y, w, h, area = st[i]
        if area < 1800 or w < 90 or h < 26:
            continue
        ar = w / float(h)
        if ar < 1.6 or ar > 5.0:
            continue
        cx, cy = cent[i]
        if not (0.3 * w_img < cx < 0.7 * w_img) or cy > 0.75 * h_img:
            continue
        # вокруг кнопки должен быть фиолетовый фон модального окна
        pad = 22
        ring = shot[max(0, y - pad):y + h + pad, max(0, x - pad):x + w + pad]
        if ring.size == 0:
            continue
        rb, rg, rr = cv2.split(ring.astype(np.float32))
        purple = ((rb > 60) & (rb < 170) & (rg < 80)
                  & ((rb - rg) > 35) & ((rr - rg) > 5))
        if float(purple.mean()) < 0.3:
            continue
        if best is None or area > best["area"]:
            best = {"x": int(cx), "y": int(cy), "area": int(area)}
    return best


def find_coin(shot: np.ndarray | None = None):
    """
    Ищет золотую монетку оверлея простоя.

    Возвращает dict {"x", "y", "area", "purple"} (центр в координатах экрана)
    или None. Монетка -- круглый золотой блоб на однотонном фиолетовом фоне.
    """
    if shot is None:
        shot = grab_monitor()
    mask = gold_mask(shot)
    num, _labels, stats, centroids = cv2.connectedComponentsWithStats(mask, connectivity=8)
    h_img = shot.shape[0]
    best = None
    for i in range(1, num):
        x, y, w, h, area = stats[i]
        if area < 1200 or area > 4200:
            continue
        if w < 40 or h < 40:
            continue
        ratio = w / float(h)
        if ratio < 0.85 or ratio > 1.2:
            continue
        if y < 150 or y + h > h_img - 200:
            continue
        pf = purple_fraction(shot, (x, y, w, h))
        if pf < 0.6:
            continue
        score = area * pf
        if best is None or score > best["score"]:
            best = {
                "score": score, "x": int(round(centroids[i][0])),
                "y": int(round(centroids[i][1])), "area": int(area), "purple": pf,
            }
    return best


def coin_click_point(shot_a: np.ndarray, t_a: float,
                     shot_b: np.ndarray, t_b: float):
    """Прогноз позиции монетки на момент клика по двум кадрам."""
    coin_b = find_coin(shot_b)
    if not coin_b:
        return None
    coin_a = find_coin(shot_a)
    x, y = coin_b["x"], coin_b["y"]
    if coin_a and t_b > t_a:
        dt = t_b - t_a
        vx = (coin_b["x"] - coin_a["x"]) / dt
        vy = (coin_b["y"] - coin_a["y"]) / dt
        speed = (vx * vx + vy * vy) ** 0.5
        if speed > 900:  # слишком быстрый скачок -- это не движение, а шум
            vx = vy = 0.0
        # клик случится примерно через 0.10 c после второго кадра
        lead = time.time() + 0.10 - t_b
        x += vx * lead
        y += vy * lead
    return int(round(x)), int(round(y))


def click_idle_coin(cfg: dict, dry_run: bool = False, context: str = "",
                    shot: np.ndarray | None = None) -> bool:
    """
    Если на экране оверлей простоя -- кликает по монетке.
    Возвращает True, если оверлей был найден (и кликнут).
    """
    if shot is None:
        shot = grab_monitor()
    coin = find_coin(shot)
    if not coin:
        return False

    where = f" ({context})" if context else ""
    print(f"[простой] найден оверлей с монеткой{where}: ({coin['x']}, {coin['y']}), "
          f"площадь={coin['area']}")
    if dry_run:
        print("[dry-run] клик по монетке пропущен.")
        return True

    for attempt in range(1, 6):
        check_stop()
        shot_a = grab_monitor()
        t_a = time.time()
        time.sleep(0.07)
        shot_b = grab_monitor()
        t_b = time.time()
        point = coin_click_point(shot_a, t_a, shot_b, t_b)
        if point is None:
            # монетка уже не видна -- оверлей закрылся
            print("[простой] оверлей исчез.")
            return True
        x, y = point
        print(f"[простой] клик по монетке #{attempt} -> ({x}, {y})")
        click(x, y)
        time.sleep(0.45)
        check_stop()
        if not find_coin():
            print("[простой] оверлей закрыт, продолжаю игру.")
            return True
        print("[простой] не попал, пробую ещё раз.")

    print("[!] не удалось закрыть оверлей простоя.")
    return True


def handle_service_screen(cfg: dict, dry_run: bool = False,
                          shot: np.ndarray | None = None) -> str | None:
    """
    Обрабатывает служебные экраны, которые не являются игровым полем.

    Возвращает:
      "coin"    -- оверлей простоя, монетка нажата;
      "send"    -- была кнопка SEND RESULT, нажата (результат отправляется заново);
      "loading" -- фиолетовая модалка без кнопок (например, "Counting your coins...");
      None      -- служебных экранов нет.
    """
    if shot is None:
        shot = grab_monitor()
    if find_coin(shot):
        click_idle_coin(cfg, dry_run, "служебный экран", shot=shot)
        return "coin"

    send = find_send_result(shot)
    if send:
        print(f"[кнопка] жму жёлтую кнопку (SEND RESULT / TRY AGAIN) -> "
              f"({send['x']}, {send['y']})")
        if not dry_run:
            click(send["x"], send["y"])
        time.sleep(1.2)
        return "send"

    if purple_modal_box(shot) is not None:
        return "loading"
    return None


def wait_out_service_screens(cfg: dict, dry_run: bool = False,
                             timeout: float = 90.0) -> None:
    """
    Ждёт, пока исчезнут служебные модалки (отправка результата и т.п.).
    Кнопку PLAY AGAIN не трогает -- её обрабатывает раунд.
    """
    end = time.time() + timeout
    announced = False
    while time.time() < end:
        check_stop()
        shot = grab_monitor()
        if find_coin(shot):
            click_idle_coin(cfg, dry_run, "ожидание", shot=shot)
            continue
        send = find_send_result(shot)
        if send:
            print(f"[кнопка] жму жёлтую кнопку (SEND RESULT / TRY AGAIN) -> "
                  f"({send['x']}, {send['y']})")
            if not dry_run:
                click(send["x"], send["y"])
            reset_shift()
            time.sleep(1.2)
            continue
        if purple_modal_box(shot) is not None:
            res = find_play_again(cfg, shot)
            if res and res["score"] >= cfg["button_threshold"] and res["plausible"]:
                return  # на экране кнопка -- пусть ею займётся раунд
            if not announced:
                print("[ожидание] идёт отправка результата, жду...")
                announced = True
            time.sleep(1.0)
            continue
        return



# --------------------------------------------------------------------------
# калибровка областей
# --------------------------------------------------------------------------
def calibrate(cfg: dict) -> dict:
    import tkinter as tk

    root = tk.Tk()
    root.title("Калибровка областей")
    root.attributes("-fullscreen", True)
    root.attributes("-topmost", True)
    root.attributes("-alpha", 0.35)
    root.configure(bg="black")
    canvas = tk.Canvas(root, bg="black", highlightthickness=0, cursor="cross")
    canvas.pack(fill="both", expand=True)

    hint = tk.Label(root, text="", font=("Segoe UI", 22, "bold"),
                    fg="#00ff88", bg="#101020", padx=24, pady=12)
    hint.place(relx=0.5, rely=0.06, anchor="center")

    state = {"phase": "left", "start": None, "rect": None}
    result = {}

    def set_hint():
        name = "ЛЕВУЮ (original)" if state["phase"] == "left" else "ПРАВУЮ (find changes)"
        hint.config(text=f"Обведите мышкой {name} картинку.  ESC — отмена")

    set_hint()

    def on_press(e):
        state["start"] = (e.x, e.y)
        if state["rect"] is not None:
            canvas.delete(state["rect"])
        state["rect"] = canvas.create_rectangle(e.x, e.y, e.x, e.y,
                                                outline="#00ff88", width=3)

    def on_drag(e):
        if state["start"] and state["rect"]:
            canvas.coords(state["rect"], *state["start"], e.x, e.y)

    def on_release(e):
        if not state["start"]:
            return
        x0, y0 = state["start"]
        x1, y1 = e.x, e.y
        state["start"] = None
        x, y = min(x0, x1), min(y0, y1)
        w, h = abs(x1 - x0), abs(y1 - y0)
        if w < 50 or h < 50:
            return
        result[state["phase"]] = {"left": x, "top": y, "width": w, "height": h}
        if state["phase"] == "left":
            state["phase"] = "right"
            set_hint()
        else:
            root.destroy()

    def on_escape(_e):
        result.clear()
        root.destroy()

    canvas.bind("<ButtonPress-1>", on_press)
    canvas.bind("<B1-Motion>", on_drag)
    canvas.bind("<ButtonRelease-1>", on_release)
    root.bind("<Escape>", on_escape)
    root.mainloop()

    if "left" not in result or "right" not in result:
        print("[calibrate] отменено, области не изменены.")
        return cfg

    cfg["left"] = result["left"]
    cfg["right"] = result["right"]
    save_config(cfg)
    print("[calibrate] левая  область:", cfg["left"])
    print("[calibrate] правая область:", cfg["right"])
    return cfg


# --------------------------------------------------------------------------
# вспомогательное
# --------------------------------------------------------------------------
def activate_page(cfg: dict) -> None:
    """
    Нейтральный клик в промежуток между панелями: активирует окно браузера.
    Первый клик после долгой паузы Windows может проглотить (активация окна).
    """
    l, r = cfg["left"], cfg["right"]
    x = (l["left"] + l["width"] + r["left"]) // 2
    y = l["top"] + l["height"] // 2
    click(x, y)
    time.sleep(0.15)


def check_config(cfg: dict) -> bool:
    ok = True
    try:
        mon = _sct.monitors[1]
        scr_w, scr_h = mon["width"], mon["height"]
    except Exception:
        scr_w = scr_h = None
    for key in ("left", "right"):
        r = cfg.get(key)
        if not isinstance(r, dict):
            print(f"[!] область '{key}' не задана. Запустите: python find_diff.py --calibrate")
            ok = False
            continue
        if r.get("width", 0) < 50 or r.get("height", 0) < 50:
            print(f"[!] область '{key}' слишком маленькая: {r}")
            ok = False
            continue
        if scr_w and (r["left"] + r["width"] > scr_w + 2
                      or r["top"] + r["height"] > scr_h + 2):
            print(f"[!] область '{key}' выходит за пределы экрана "
                  f"{scr_w}x{scr_h} -- окно/разрешение изменились, "
                  f"запустите: python find_diff.py --calibrate")
            ok = False
    return ok


def to_screen(cfg: dict, side: str, point, dxdy) -> tuple[int, int]:
    dx, dy = dxdy
    if side == "left":
        r, off = cfg["left"], (max(0, dx), max(0, dy))
    else:
        r, off = cfg["right"], (max(0, -dx), max(0, -dy))
    return r["left"] + point[0] + off[0], r["top"] + point[1] + off[1]


def expand_box(box, pad, w, h):
    x, y, bw, bh = box
    x0 = max(0, x - pad)
    y0 = max(0, y - pad)
    x1 = min(w, x + bw + pad)
    y1 = min(h, y + bh + pad)
    return x0, y0, x1, y1


# --------------------------------------------------------------------------
# один раунд
# --------------------------------------------------------------------------
def click_difference(cfg: dict, blob: dict, panels: dict, dry_run: bool) -> bool:
    """
    Кликает по отличию один раз (по выбранной панели).
    Второй клик по другой панели делать нельзя: промах = штраф,
    а три промаха заканчивают раунд.
    """
    side = cfg["click_side"]

    target = (blob["x"], blob["y"])
    L = panels["L"]
    h, w = L.shape[:2]
    target = (min(max(target[0], 6), w - 6), min(max(target[1], 6), h - 6))
    sx, sy = to_screen(cfg, side, target, (panels["dx"], panels["dy"]))
    print(f"    клик по панели '{side}' -> ({sx}, {sy})")
    if dry_run:
        return True
    check_stop()
    click(sx, sy)
    time.sleep(cfg["click_pause"])
    return True


def play_round(cfg: dict, dry_run: bool = False) -> bool:
    print("\n=== Раунд: ищу отличия ===")
    reset_shift()
    clicked: list[tuple[int, int]] = []
    clicks = 0
    empty_scans = 0
    started = time.time()
    deadline = started + 180

    # служебные экраны перед раундом (монетка, отправка результата и т.п.)
    wait_out_service_screens(cfg, dry_run, timeout=60.0)
    reset_shift()

    while clicks < cfg["max_clicks_per_round"] and time.time() < deadline:
        check_stop()

        shot = grab_monitor()
        state = handle_service_screen(cfg, dry_run, shot)
        if state == "coin":
            reset_shift()
            empty_scans = 0
            time.sleep(0.5)
            continue
        if state == "send":
            reset_shift()
            empty_scans = 0
            continue
        if state == "loading":
            res = find_play_again(cfg, shot)
            if res and res["score"] >= cfg["button_threshold"] and res["plausible"]:
                print("  ...раунд завершён (на экране плашка), останавливаю поиск")
                break
            print("  ...служебный экран (отправка результата), жду")
            time.sleep(1.0)
            continue

        blobs, panels, _mask, coverage = scan_differences(cfg)
        # экран сменился -- отличия больше не ищем
        if coverage > 0.30:
            print(f"  ...экран изменился (закрашено {coverage * 100:.0f}%), останавливаю поиск")
            os.makedirs(DEBUG_DIR, exist_ok=True)
            imwrite_unicode(debug_png("coverage"), grab_monitor())
            break

        fresh = [b for b in blobs
                 if all((b["x"] - px) ** 2 + (b["y"] - py) ** 2 > cfg["click_radius"] ** 2
                        for px, py in clicked)]

        if not fresh:
            empty_scans += 1
            if not blobs:
                print(f"  ...отличий не видно (попытка {empty_scans})")
            else:
                print(f"  ...все видимые отличия уже прокликаны (попытка {empty_scans})")
            if empty_scans >= cfg["empty_scans_to_finish"]:
                break
            time.sleep(0.3)
            continue

        empty_scans = 0
        target = fresh[0]
        print(f"  отличие #{clicks + 1}: площадь={target['area']}")
        ok = click_difference(cfg, target, panels, dry_run)
        if not ok:
            print("  [!] не удалось подтвердить клик, помечаю как обработанное")
        clicks += 1
        clicked.append((target["x"], target["y"]))
        time.sleep(0.15)

    print(f"[раунд] кликов: {clicks}, время: {time.time() - started:.1f} c")

    # ---- кнопка PLAY AGAIN ----
    print("[кнопка] жду появления PLAY AGAIN...")
    end = time.time() + cfg["button_wait"]
    hard_end = time.time() + 180.0
    best_score = 0.0
    while time.time() < end:
        check_stop()
        shot = grab_monitor()
        if find_coin(shot):
            click_idle_coin(cfg, dry_run, "жду кнопку", shot=shot)
            continue
        send = find_send_result(shot)
        if send:
            print(f"[кнопка] жму жёлтую кнопку (SEND RESULT / TRY AGAIN) -> "
                  f"({send['x']}, {send['y']})")
            if not dry_run:
                click(send["x"], send["y"])
            time.sleep(1.5)
            return True  # вместо кнопки PLAY AGAIN -- жёлтая кнопка действия
        res = find_play_again(cfg, shot)
        if res:
            best_score = max(best_score, res["score"])
            if res["score"] >= cfg["button_threshold"] and res["plausible"]:
                return press_play_again(cfg, res, dry_run)
        if purple_modal_box(shot) is not None:
            if time.time() > hard_end:
                print("[!] отправка результата не завершилась за 3 минуты.")
                break
            end = max(end, time.time() + 8.0)  # экран ещё грузится -- ждём дальше
            time.sleep(1.0)
            continue
        time.sleep(0.35)

    print(f"[кнопка] не найдена (лучший score={best_score:.2f}).")
    os.makedirs(DEBUG_DIR, exist_ok=True)
    fail_png = debug_png("no_button")
    imwrite_unicode(fail_png, grab_monitor())
    print(f"[кнопка] скриншот сохранён: {fail_png}")

    if cfg.get("button_point"):
        x, y = cfg["button_point"]
        shot = grab_monitor()
        if green_fraction(shot, x, y, 90) >= 0.15:
            print(f"[кнопка] кликаю по сохранённой точке ({x}, {y}).")
            if not dry_run:
                click(x, y)
                time.sleep(1.2)
            return True
        print("[кнопка] сохранённая точка больше не похожа на кнопку, не кликаю.")
    return False


def press_play_again(cfg: dict, res: dict, dry_run: bool) -> bool:
    print(f"[кнопка] найдена: score={res['score']:.3f}, "
          f"зелёного={res['green_frac'] * 100:.0f}%, "
          f"центр=({res['x']}, {res['y']}), масштаб={res['scale']:.2f}")
    cfg["button_point"] = [res["x"], res["y"]]
    cfg["button_scale_hint"] = round(res["scale"], 3)
    save_config(cfg)
    if dry_run:
        print("[dry-run] клик по кнопке пропущен.")
        return True
    check_stop()
    click(res["x"], res["y"])
    if not button_gone(cfg, timeout=5.0):
        print("[кнопка] не исчезла, нажимаю ещё раз")
        click(res["x"], res["y"])
    time.sleep(1.0)
    return True


def green_fraction(shot: np.ndarray, x: int, y: int, size: int) -> float:
    h, w = shot.shape[:2]
    half = size // 2
    x0, y0 = max(0, x - half), max(0, y - half)
    x1, y1 = min(w, x + half), min(h, y + half)
    if x1 <= x0 or y1 <= y0:
        return 0.0
    return float((green_mask(shot[y0:y1, x0:x1]) > 0).mean())


def button_gone(cfg: dict, timeout: float = 5.0) -> bool:
    end = time.time() + timeout
    while time.time() < end:
        check_stop()
        res = find_play_again(cfg)
        if not res or res["score"] < cfg["button_threshold"] or not res["plausible"]:
            return True
        time.sleep(0.4)
    return False


def wait_for_board(cfg: dict, timeout: float = 40.0) -> None:
    print("[игра] жду новое поле...")
    end = time.time() + timeout
    while time.time() < end:
        check_stop()
        shot = grab_monitor()
        if find_coin(shot):
            click_idle_coin(cfg, dry_run=False, context="жду поле", shot=shot)
            reset_shift()
            time.sleep(0.5)
            continue
        send = find_send_result(shot)
        if send:
            print(f"[сеть] жму SEND RESULT -> ({send['x']}, {send['y']})")
            click(send["x"], send["y"])
            time.sleep(1.2)
            continue
        if purple_modal_box(shot) is not None:
            res = find_play_again(cfg, shot)
            if res and res["score"] >= cfg["button_threshold"] and res["plausible"]:
                # игра всё ещё на плашке -- нажмём её ещё раз
                press_play_again(cfg, res, False)
                continue
            print("[игра] жду, пока игра отправит результат...")
            time.sleep(1.0)
            continue
        reset_shift()
        blobs, _p, _m, coverage = scan_differences(cfg)
        if blobs and coverage < 0.15:
            print("[игра] поле на месте.")
            time.sleep(0.3)
            return
        time.sleep(0.5)
    print("[игра] новое поле не появилось, продолжаю.")


# --------------------------------------------------------------------------
# main
# --------------------------------------------------------------------------
def main() -> int:
    parser = argparse.ArgumentParser(description="Автопоиск отличий в игре")
    parser.add_argument("--calibrate", action="store_true", help="выделить области мышкой")
    parser.add_argument("--loop", type=int, default=None,
                        help="сколько раундов пройти (0 = бесконечно)")
    parser.add_argument("--dry-run", action="store_true",
                        help="не кликать, только показать цели")
    parser.add_argument("--debug", action="store_true",
                        help="сохранять отладочные картинки")
    parser.add_argument("--delay", type=float, default=0.0,
                        help="пауза перед стартом (переключитесь в браузер), сек")
    parser.add_argument("--minutes", type=float, default=0.0,
                        help="остановиться через N минут (0 = без ограничения)")
    parser.add_argument("--log", default=None,
                        help="дублировать вывод в файл (UTF-8)")
    parser.add_argument("--test-button", action="store_true",
                        help="проверить поиск кнопки на текущем экране")
    parser.add_argument("--test-coin", action="store_true",
                        help="проверить поиск монетки оверлея простоя")
    parser.add_argument("--set-regions", nargs=2, metavar=("LEFT", "RIGHT"),
                        help='вручную: LEFT="x,y,w,h" RIGHT="x,y,w,h"')
    args = parser.parse_args()

    if args.log:
        log_dir = os.path.dirname(os.path.abspath(args.log))
        if log_dir:
            os.makedirs(log_dir, exist_ok=True)
        log_file = open(args.log, "w", encoding="utf-8", buffering=1)
        sys.stdout = _Tee(sys.__stdout__, log_file)
        print(f"[лог] пишу в {os.path.abspath(args.log)}")

    cfg = load_config()

    if args.set_regions:
        for key, val in zip(("left", "right"), args.set_regions):
            x, y, w, h = (int(v) for v in val.split(","))
            cfg[key] = {"left": x, "top": y, "width": w, "height": h}
        save_config(cfg)
        print("[config] области сохранены.")

    if args.calibrate:
        cfg = calibrate(cfg)

    if args.test_button:
        res = find_play_again(cfg)
        print(res)
        if res and res["score"] >= cfg["button_threshold"]:
            print("[ok] кнопка найдена.")
            return 0
        print("[!] кнопка не найдена.")
        return 1

    if args.test_coin:
        coin = find_coin()
        print(coin if coin else "монетка не найдена")
        return 0 if coin else 1

    if not check_config(cfg):
        return 2

    if args.delay > 0:
        print(f"[старт] через {args.delay:.0f} c (ESC — отмена)...")
        end = time.time() + args.delay
        while time.time() < end:
            check_stop()
            time.sleep(0.1)

    rounds = cfg["rounds"] if args.loop is None else args.loop
    if not args.dry_run:
        activate_page(cfg)  # чтобы первый клик не съела активация окна
    if args.minutes and args.minutes > 0:
        global _deadline
        _deadline = time.time() + args.minutes * 60.0
        print(f"[старт] раундов: {'бесконечно' if rounds == 0 else rounds}, "
              f"лимит времени: {args.minutes:.0f} мин")
    else:
        print(f"[старт] раундов: {'бесконечно' if rounds == 0 else rounds}"
              f"{', dry-run' if args.dry_run else ''}")

    done = 0
    fails = 0
    t_start = time.time()
    try:
        while True:
            check_stop()
            if deadline_hit():
                print("[итог] время вышло — останавливаюсь.")
                break

            print(f"\n===== Раунд №{done + 1} =====")
            ok = play_round(cfg, dry_run=args.dry_run)

            if not ok and not args.dry_run:
                fails += 1
                print(f"[!] раунд не удалось завершить (подряд: {fails})")
                time.sleep(3.0)
                if fails >= 5:
                    print("[!] 5 неудач подряд — останавливаюсь.")
                    break
                continue

            fails = 0
            done += 1
            print(f"[прогресс] раундов: {done}, время в работе: "
                  f"{(time.time() - t_start) / 60:.1f} мин")

            if rounds and done >= rounds:
                break
            if args.dry_run:
                time.sleep(1.0)
            elif not deadline_hit():
                wait_for_board(cfg)
    except StopRequested:
        print("\n[!] ESC — остановлено пользователем, выхожу.")
        print(f"[итог] раундов обработано: {done}, "
              f"время: {(time.time() - t_start) / 60:.1f} мин")
        return 0

    print(f"[итог] раундов обработано: {done}, "
          f"время: {(time.time() - t_start) / 60:.1f} мин")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except StopRequested:
        print("\n[!] ESC — остановлено.")
        sys.exit(0)
    except KeyboardInterrupt:
        print("\n[!] Прервано.")
        sys.exit(0)
