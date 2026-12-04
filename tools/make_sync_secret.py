"""Создаёт sync_secret.py из переменных окружения (для сборки).

Токен не хранится в репозитории: при сборке GitHub Actions подставляет секреты
SYNC_API_URL и SYNC_API_TOKEN, этот скрипт пишет одноимённый модуль рядом с
клиентом, и PyInstaller/Buildozer упаковывают его в exe/apk.

Локальная сборка: задайте переменные и запустите
    set TABEL_SYNC_URL=https://script.google.com/macros/s/.../exec
    set TABEL_SYNC_TOKEN=...
    python tools\\make_sync_secret.py
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TARGETS = {
    "windows": os.path.join(ROOT, "windows", "sync_secret.py"),
    "android": os.path.join(ROOT, "android", "sync_secret.py"),
}

TEMPLATE = '''# -*- coding: utf-8 -*-
"""Сгенерировано автоматически ({source}). В репозиторий не попадает."""

SYNC_API_URL = {url!r}
SYNC_API_TOKEN = {token!r}
'''


def main(argv):
    url = os.environ.get("TABEL_SYNC_URL", "").strip()
    token = os.environ.get("TABEL_SYNC_TOKEN", "").strip()
    if len(argv) >= 3:
        url, token = argv[1].strip(), argv[2].strip()
    if not (url and token):
        print("ОШИБКА: не заданы TABEL_SYNC_URL и TABEL_SYNC_TOKEN.")
        print("Собранная программа не сможет подключиться к серверу.")
        return 2
    source = "переменные окружения" if len(argv) < 3 else "аргументы командной строки"
    body = TEMPLATE.format(url=url, token=token, source=source)
    for name, path in TARGETS.items():
        with open(path, "w", encoding="utf-8") as f:
            f.write(body)
        print("создан %s" % os.path.relpath(path, ROOT))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
