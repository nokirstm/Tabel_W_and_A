# -- coding: utf-8 -*-
"""Настройки подключения к серверу (URL + токен).

Токен НЕ должен лежать в репозитории. Он берётся по порядку:
  1) локальный файл sync_config.json в папке данных приложения
     (%APPDATA%\\TabelUcheta\\sync_config.json на Windows, приватная папка на Android);
  2) переменные окружения TABEL_SYNC_URL / TABEL_SYNC_TOKEN;
  3) модуль sync_secret.py, который создаётся при сборке из GitHub Secrets.

Так собранная программа подключается «из коробки», а исходники остаются чистыми.
"""
import json
import os

CONFIG_FILENAME = "sync_config.json"


def _data_dir():
    try:
        from timecard_core import default_data_dir
        return default_data_dir()
    except Exception:
        appdata = os.environ.get("APPDATA")
        if appdata:
            return os.path.join(appdata, "TabelUcheta")
        return os.path.expanduser("~")


def config_path():
    return os.path.join(_data_dir(), CONFIG_FILENAME)


def _read_file(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return str(data.get("url") or ""), str(data.get("token") or "")
    except Exception:
        return "", ""


def _read_env():
    return (os.environ.get("TABEL_SYNC_URL", "").strip(),
            os.environ.get("TABEL_SYNC_TOKEN", "").strip())


def _read_embedded():
    try:
        import sync_secret
    except Exception:
        return "", ""
    return (str(getattr(sync_secret, "SYNC_API_URL", "") or ""),
            str(getattr(sync_secret, "SYNC_API_TOKEN", "") or ""))


def load_sync_config(path=None):
    """Возвращает (url, token). Пустые строки означают «сервер не настроен»."""
    url, token = _read_file(path or config_path())
    if url and token:
        return url, token
    env_url, env_token = _read_env()
    url = url or env_url
    token = token or env_token
    if url and token:
        return url, token
    emb_url, emb_token = _read_embedded()
    return url or emb_url, token or emb_token


def save_sync_config(url, token, path=None):
    """Сохраняет локальные настройки (перекрывают встроенные при сборке)."""
    path = path or config_path()
    folder = os.path.dirname(path)
    if folder:
        os.makedirs(folder, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"url": str(url or "").strip(), "token": str(token or "").strip()},
                  f, ensure_ascii=False, indent=2)
    return path


def is_configured(url, token):
    return bool(str(url or "").strip() and str(token or "").strip())
