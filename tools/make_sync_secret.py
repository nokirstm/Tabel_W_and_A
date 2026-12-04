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


def _say(text):
    """Печать без сюрпризов кодировки: на Windows-раннере stdout бывает cp1252."""
    try:
        print(text)
    except UnicodeEncodeError:
        print(text.encode("ascii", "replace").decode("ascii"))


def main(argv):
    url = os.environ.get("TABEL_SYNC_URL", "").strip()
    token = os.environ.get("TABEL_SYNC_TOKEN", "").strip()
    if len(argv) >= 3:
        url, token = argv[1].strip(), argv[2].strip()
    if not (url and token):
        _say("ERROR: TABEL_SYNC_URL and TABEL_SYNC_TOKEN are not set.")
        _say("The built program will not be able to connect to the server.")
        return 2
    source = "environment" if len(argv) < 3 else "command line"
    body = TEMPLATE.format(url=url, token=token, source=source)
    for name, path in TARGETS.items():
        with open(path, "w", encoding="utf-8") as f:
            f.write(body)
        _say("created %s" % os.path.relpath(path, ROOT))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
