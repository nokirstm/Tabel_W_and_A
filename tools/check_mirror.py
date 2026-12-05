"""Проверяет, что зеркальные файлы core/ и android/ совпадают байт-в-байт.

Правило проекта: расчётное ядро и сетевой клиент обязаны быть одинаковыми на
Windows и Android, иначе платформы начинают считать по-разному.
Запуск: python tools/check_mirror.py  (возвращает 1 при расхождении).
Вывод только ASCII: на Windows-раннере консоль cp1252 и русский текст роняет шаг.
"""
import hashlib
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

PAIRS = [
    ("core/timecard_core.py", "android/timecard_core.py"),
    ("core/sync_client.py", "android/sync_client.py"),
    ("core/reports.py", "android/reports.py"),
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
            print("SKIP  %s / %s: file is absent in this branch" % (left, right))
            continue
        dl, dr = _digest(pl), _digest(pr)
        checked += 1
        if dl == dr:
            print("OK    %s == %s" % (left, right))
        else:
            print("FAIL  %s != %s (%s vs %s)" % (left, right, dl[:12], dr[:12]))
            ok = False
    if not checked:
        print("NOTHING CHECKED: mirrored files not found")
        return 1
    print("MIRROR:", "ok" if ok else "diverged")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
