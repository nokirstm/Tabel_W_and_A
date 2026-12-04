"""Замена библиотеки requests на стандартный urllib — только для тестов.

Приложение использует requests (он есть в requirements.txt и в APK), но в
тестовом окружении его может не быть. Модуль повторяет нужный минимум API,
чтобы проверять сетевую логику по-настоящему, через HTTP.
"""
import json as _json
import socket
import urllib.error
import urllib.parse
import urllib.request


class RequestException(Exception):
    pass


class Timeout(RequestException):
    pass


class ConnectionError(RequestException):  # noqa: A001 - повторяем имя из requests
    pass


class exceptions:  # noqa: N801 - имитируем requests.exceptions
    Timeout = Timeout
    ConnectionError = ConnectionError
    RequestException = RequestException


class _Response:
    def __init__(self, body):
        self.content = body
        self.status_code = 200

    def json(self):
        return _json.loads(self.content.decode("utf-8"))


class _DictResponse:
    """Ответ внутрипроцессного транспорта: уже разобранный JSON."""

    def __init__(self, obj):
        self._obj = obj
        self.status_code = 200

    def json(self):
        return self._obj


_TRANSPORT = None


def use_transport(func):
    """Подменяет сеть функцией func(method, url, payload) -> dict (для тестов)."""
    global _TRANSPORT
    _TRANSPORT = func


def _open(request, timeout):
    try:
        with urllib.request.urlopen(request, timeout=timeout) as resp:
            return _Response(resp.read())
    except socket.timeout as exc:
        raise Timeout(str(exc))
    except urllib.error.URLError as exc:
        if isinstance(exc.reason, socket.timeout):
            raise Timeout(str(exc))
        raise ConnectionError(str(exc))
    except OSError as exc:
        raise ConnectionError(str(exc))


def post(url, json=None, timeout=15):
    if _TRANSPORT is not None:
        return _DictResponse(_TRANSPORT("POST", url, json))
    body = _json.dumps(json or {}, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        url, data=body, headers={"Content-Type": "application/json; charset=utf-8"})
    return _open(request, timeout)


def get(url, params=None, timeout=15):
    if _TRANSPORT is not None:
        return _DictResponse(_TRANSPORT("GET", url, params))
    if params:
        url = url + ("&" if "?" in url else "?") + urllib.parse.urlencode(params)
    return _open(urllib.request.Request(url, method="GET"), timeout)
