"""Проверяет, что зеркальные файлы core/ и android/ совпадают байт-в-байт.

Правило проекта: расчётное ядро и сетевой клиент обязаны быть одинаковыми на
Windows и Android, иначе платформы начинают считать по-разному.
Запуск: python tools/check_mirror.py  (возвращает 1 при расхождении).
"""
import hashlib
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

PAIRS = [
    ("core/timecard_core.py", "android/timecard_core.py"),
    ("core/sync_client.py", "android/sync_client.py"),
]


def _digest(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def main():
    ok = True
    checked = 0
    for left, right in PAIRS:
        pl, pr = os.path.join(ROOT, left), os.path.join(ROOT, right)
        if not (os.path.exists(pl) and os.path.exists(pr)):
            print("SKIP  %s / %s: в этой ветке файла нет" % (left, right))
            continue
        dl, dr = _digest(pl), _digest(pr)
        checked += 1
        if dl == dr:
            print("OK    %s == %s" % (left, right))
        else:
            print("FAIL  %s != %s (%s vs %s)" % (left, right, dl[:12], dr[:12]))
            ok = False
    if not checked:
        print("НЕЧЕГО ПРОВЕРЯТЬ: зеркальные файлы не найдены")
        return 1
    print("ЗЕРКАЛО:", "в порядке" if ok else "РАСХОДИТСЯ")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
