"""Мини-сервер, повторяющий логику code.gs для локальных тестов.

Два режима:
  * handle(data) — прямой вызов обработчика без сети (используется тестами,
    поэтому тесты быстрые и не зависят от сокетов);
  * MockServer(...).url — настоящий HTTP на 127.0.0.1, если нужна ручная проверка.
"""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class State:
    def __init__(self, api_token="test-token", employee_id="emp-1",
                 employee_token="emp-token", device_id="device-1"):
        self.api_token = api_token
        self.employee_id = employee_id
        self.employee_token = employee_token
        self.device_id = device_id
        self.days = {}             # date -> {"version": int, "payload": dict}
        self.busy_left = 0         # сколько запросов ответить "busy"
        self.permanent_error = ""  # если задано — всегда этот отказ
        self.received = []         # журнал принятых day_updated
        self.old_server = False    # имитация code.gs без поля current_approved
        self.lock = threading.Lock()

    # ------------------------------------------------------------------ логика code.gs
    def handle(self, data):
        data = data or {}
        with self.lock:
            if self.busy_left > 0:
                self.busy_left -= 1
                return {"ok": False, "error": "busy"}
            if self.permanent_error:
                return {"ok": False, "error": self.permanent_error}
            if data.get("api_token") != self.api_token:
                return {"ok": False, "error": "unauthorized api_token"}
            if data.get("command") != "day_updated":
                return {"ok": True, "status": "ignored"}

            if data.get("employee_id") != self.employee_id:
                return {"ok": False, "error": "employee not found"}
            if data.get("employee_token") != self.employee_token:
                return {"ok": False, "error": "invalid employee_token"}
            if data.get("device_id") != self.device_id:
                return {"ok": False, "error": "device not linked to employee"}

            payload = data.get("payload") or {}
            date = payload.get("date") or ""
            try:
                version = int(payload.get("version") or 1)
            except (TypeError, ValueError):
                return {"ok": False, "error": "valid integer version required in payload"}
            if not date:
                return {"ok": False, "error": "valid date required in payload"}

            current = self.days.get(date)
            if current and int(current["version"]) >= version:
                entry = (current.get("payload") or {}).get("entry") or {}
                conflict = {"ok": True, "status": "conflict",
                            "current_version": int(current["version"])}
                if not self.old_server:
                    conflict["current_approved"] = bool(entry.get("approved_at"))
                return conflict
            self.days[date] = {"version": version, "payload": payload}
            self.received.append({"date": date, "version": version, "payload": payload})
            return {"ok": True, "status": "synced"}

    def queue_items(self, device_id):
        return {"ok": True, "items": []}


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

    def log_message(self, fmt, *args):
        pass

    def _reply(self, obj):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self._reply(self.server.state.queue_items(""))

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            data = json.loads(raw.decode("utf-8"))
        except ValueError:
            return self._reply({"ok": False, "error": "invalid JSON"})
        self._reply(self.server.state.handle(data))


class MockServer:
    def __init__(self, **state_kwargs):
        self.state = State(**state_kwargs)
        self._httpd = None
        self.thread = None

    @property
    def httpd(self):
        """HTTP-сервер поднимается только по требованию (для ручных проверок)."""
        if self._httpd is None:
            self._httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
            self._httpd.state = self.state
        return self._httpd

    @property
    def url(self):
        host, port = self.httpd.server_address
        return "http://%s:%d/exec" % (host, port)

    def transport(self, method, url, payload=None):
        """Внутрипроцессный транспорт для клиента: без сокетов и таймаутов."""
        if method == "GET":
            return self.state.queue_items("")
        return self.state.handle(payload)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    # для ручной проверки через настоящий HTTP
    def serve_http(self):
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        return self.url

    def stop_http(self):
        if self._httpd is not None:
            self._httpd.shutdown()
            self._httpd.server_close()
            self._httpd = None
