#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Краткая сводка по логам прогонов: раунды, ошибки, предупреждения."""
import re
import sys


def summarize(path: str) -> bool:
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            text = f.read()
    except OSError as e:
        print(f"{path}: не открыть ({e})")
        return False

    lines = text.splitlines()
    rounds = sum(1 for ln in lines if ln.startswith("===== Раунд"))
    done = [int(x) for x in re.findall(r"\[прогресс\] раундов: (\d+)", text)]
    failed_rounds = len(re.findall(r"раунд не удалось завершить", text))
    button_miss = len(re.findall(r"\[кнопка\] не найдена", text))
    coin_fail = len(re.findall(r"не удалось закрыть оверлей", text))
    clicks = sum(int(x) for x in re.findall(r"\[раунд\] кликов: (\d+)", text))
    stop = "[!] ESC" in text
    deadline = "время вышло" in text

    warnings = [ln for ln in lines
                if ln.startswith("[!]") or "не удалось подтвердить клик" in ln]

    ok = (failed_rounds == 0 and button_miss == 0 and coin_fail == 0)

    print(f"=== {path}")
    print(f"    раундов начато: {rounds}, завершено: {done[-1] if done else 0}, "
          f"кликов: {clicks}")
    print(f"    сбоев раундов: {failed_rounds}, кнопка не найдена: {button_miss}, "
          f"оверлей не закрыт: {coin_fail}")
    print(f"    остановка: {'ESC' if stop else ('лимит времени' if deadline else 'нет')}")
    if warnings:
        print(f"    предупреждения ({len(warnings)}):")
        for w in warnings[:12]:
            print(f"      {w.strip()}")
    print(f"    ИТОГ: {'OK' if ok else 'ЕСТЬ ОШИБКИ'}")
    return ok


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("usage: python check_log.py <log> [log ...]")
        sys.exit(2)
    results = [summarize(p) for p in sys.argv[1:]]
    sys.exit(0 if all(results) else 1)
