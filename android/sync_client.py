# -- coding: utf-8 --
"""Сетевой клиент синхронизации.
ЗЕРКАЛО: core/sync_client.py и android/sync_client.py обязаны совпадать байт-в-байт."""
import os
import json
import time
import uuid
import threading
import requests

class SyncClient:
    # Apps Script просыпается 20-30 с: боевым командам нужен запас, опросу — нет.
    WRITE_TIMEOUT = 30
    POLL_TIMEOUT = 15

    def __init__(self, api_url, api_token, device_id_file):
        self.api_url = api_url
        self.api_token = api_token
        self.device_id_file = device_id_file
        self.device_id = self._load_or_create_device_id()
        self.employee_id = ""
        self.employee_token = ""

    def _load_or_create_device_id(self):
        try:
            if os.path.exists(self.device_id_file):
                with open(self.device_id_file, "r", encoding="utf-8") as f:
                    did = f.read().strip()
                if did:
                    return did
        except Exception:
            pass
        did = str(uuid.uuid4())
        try:
            with open(self.device_id_file, "w", encoding="utf-8") as f:
                f.write(did)
        except Exception:
            pass
        return did

    def set_credentials(self, employee_id, employee_token):
        self.employee_id = str(employee_id or "")
        self.employee_token = str(employee_token or "")

    def _make_request(self, command, payload=None, employee_id=None, employee_token=None):
        data = {
            "api_token": self.api_token,
            "command": command,
            "device_id": self.device_id,
            "request_id": str(uuid.uuid4()),
            "payload": payload or {},
        }
        if employee_id:
            data["employee_id"] = employee_id
        if employee_token:
            data["employee_token"] = employee_token
        attempts = 1 if command == "poll_commands" else 2
        timeout = self.POLL_TIMEOUT if command == "poll_commands" else self.WRITE_TIMEOUT
        last = {"ok": False, "error": "timeout"}
        for _ in range(attempts):
            try:
                resp = requests.post(self.api_url, json=data, timeout=timeout)
                return resp.json()
            except requests.exceptions.Timeout:
                last = {"ok": False, "error": "timeout"}
            except requests.exceptions.ConnectionError:
                return {"ok": False, "error": "no_connection"}
            except Exception as e:
                return {"ok": False, "error": str(e)}
        return last

    def _get_queue(self):
        try:
            resp = requests.get(
                self.api_url,
                params={"api_token": self.api_token, "deviceId": self.device_id, "markDelivered": "1"},
                timeout=self.POLL_TIMEOUT)
            return resp.json()
        except requests.exceptions.Timeout:
            return {"ok": False, "error": "timeout"}
        except requests.exceptions.ConnectionError:
            return {"ok": False, "error": "no_connection"}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    # ------------------------------------------------------------- исходящая очередь
    RETRYABLE_ERRORS = ("busy", "timeout", "no_connection", "server_error", "internal")
    PERMANENT_ERRORS = ("unauthorized api_token", "employee not found", "invalid employee_token",
                        "device not linked to employee", "employee is archived")

    @staticmethod
    def backoff_seconds(attempts):
        """5, 10, 20, 40, 80, 160, 300, 300… секунд — чтобы не долбить занятый сервер."""
        return min(300, 5 * (2 ** min(int(attempts or 0), 6)))

    def send_blocking(self, command, payload=None, employee_id=None, employee_token=None, timeout=15):
        return self._make_request(command, payload, employee_id, employee_token)

    def flush_outbox(self, storage, log=None, limit=200):
        """Отправляет накопленные дни. Возвращает сводку: sent/retried/rejected.

        Правила: успех — день убирается из очереди; conflict — версия поднимается выше
        серверной и запись повторяется; busy/timeout/сеть — повтор с нарастающей паузой;
        отказ по правам — окончательно (день помечается rejected)."""
        sent = retried = rejected = 0
        last_error = ""

        def note(kind, text):
            if log:
                try: log(kind, text)
                except Exception: pass

        for row in storage.pending_outbox(limit=limit):
            date = str(row.get("key") or "")
            row_id = int(row.get("id") or 0)
            try:
                payload = json.loads(row.get("payload") or "{}")
            except (TypeError, ValueError):
                storage.reject_outbox(row_id, "bad payload", date, commit=False)
                rejected += 1
                note("outbox", "день %s: битый payload, отправка отменена" % date)
                continue

            emp_id = self.employee_id or str(row.get("employee_id") or "")
            row_emp = str(row.get("employee_id") or "")
            if row_emp and emp_id and row_emp != emp_id:
                # Строка из очереди прежнего аккаунта: отправлять её новому нельзя.
                storage.finish_outbox(row_id, None, commit=False)
                note("outbox", "день %s: очередь прежнего аккаунта, пропущено" % date)
                continue
            try: version = int(row.get("version") or 1)
            except (TypeError, ValueError): version = 1
            body = {"date": date, "entry": payload, "version": version}
            result = self._make_request("day_updated", body, emp_id, self.employee_token)

            if result.get("ok") and result.get("status") == "synced":
                storage.finish_outbox(row_id, date, commit=False)
                sent += 1
                note("outbox", "день %s отправлен" % date)
                continue

            if result.get("ok") and result.get("status") == "conflict":
                # current_approved === False приходит только от обновлённого сервера.
                # Если поле не пришло (старый code.gs) — считаем, что сервер главнее,
                # чтобы не перезаписать одобренный день.
                if result.get("current_approved") is not False:
                    storage.finish_outbox(row_id, date, commit=False)
                    sent += 1
                    note("outbox", "день %s: на сервере новее, локальная копия закрыта" % date)
                    continue
                try: current = int(result.get("current_version") or 0)
                except (TypeError, ValueError): current = 0
                new_version = current + 1
                storage.set_day_version(date, new_version)
                storage.retry_outbox(row_id, "conflict", 0, version=new_version, commit=False)
                retried += 1
                note("outbox", "день %s: конфликт версий, повышаю до v%d" % (date, new_version))
                continue

            error = str(result.get("error") or "")
            if error in self.PERMANENT_ERRORS:
                storage.reject_outbox(row_id, error, date, commit=False)
                rejected += 1
                note("outbox", "день %s отклонён сервером: %s" % (date, error))
                continue

            attempts = int(row.get("attempts") or 0)
            delay = self.backoff_seconds(attempts)
            storage.retry_outbox(row_id, error or "unknown", delay, commit=False)
            retried += 1
            last_error = error
            note("outbox", "день %s: %s, повтор через %d с" % (date, error or "нет связи", delay))

        try: storage.commit()
        except Exception: pass
        return {"sent": sent, "retried": retried, "rejected": rejected, "error": last_error}

    def send_async(self, method_name, *args, callback=None):
        def worker():
            try:
                if method_name == "create_account":
                    res = self._make_request("create_account", {"name": args[0], "birth_date": args[1]})
                elif method_name == "create_manager":
                    res = self._make_request("create_manager", {"name": args[0], "birth_date": args[1]})
                elif method_name == "create_employee":
                    res = self._make_request("create_employee", {"manager_id": args[0], "manager_token": args[1], "name": args[2], "birth_date": args[3]})
                elif method_name == "list_employees":
                    res = self._make_request("list_employees", {"manager_id": args[0], "manager_token": args[1]})
                elif method_name == "attach_employee":
                    res = self._make_request("attach_employee", {"manager_id": args[0], "manager_token": args[1], "name": args[2], "birth_date": args[3]})
                elif method_name == "transfer_employee":
                    res = self._make_request("transfer_employee", {"manager_id": args[0], "manager_token": args[1], "name": args[2], "birth_date": args[3]})
                elif method_name == "bind_device":
                    res = self._make_request("bind_device", {"employee_token": args[0], "name": args[1] if len(args) > 1 else None, "birth_date": args[2] if len(args) > 2 else None})
                elif method_name == "restore_account":
                    res = self._make_request("restore_account", {"name": args[0], "birth_date": args[1], "device_type": args[2] if len(args) > 2 else "android"})
                elif method_name == "day_updated":
                    res = self._make_request("day_updated", {"date": args[2], "entry": args[3], "version": args[4]}, args[0], args[1])
                elif method_name == "day_approved":
                    res = self._make_request("day_approved", {"date": args[2], "version": args[3]}, args[0], args[1])
                elif method_name == "approve_employee_day":
                    res = self._make_request("approve_employee_day", {"manager_id": args[0], "manager_token": args[1], "employee_id": args[2], "date": args[3], "version": args[4]})
                elif method_name == "unlink_windows":
                    res = self._make_request("unlink_windows", {"employee_id": args[0], "employee_token": args[1]})
                elif method_name == "fetch_employee_state":
                    res = self._make_request("fetch_employee_state", {"manager_id": args[0], "manager_token": args[1], "employee_id": args[2]})
                elif method_name == "archive_employee":
                    res = self._make_request("archive_employee", {"manager_id": args[0], "manager_token": args[1], "employee_id": args[2]})
                elif method_name == "unarchive_employee":
                    res = self._make_request("unarchive_employee", {"manager_id": args[0], "manager_token": args[1], "employee_id": args[2]})
                elif method_name == "list_archived_employees":
                    res = self._make_request("list_archived_employees", {"manager_id": args[0], "manager_token": args[1]})
                elif method_name == "payment_date_entered":
                    res = self._make_request("payment_date_entered", {"week_id": args[2], "payment_date": args[3], "version": args[4]}, args[0], args[1])
                elif method_name == "payment_received":
                    res = self._make_request("payment_received", {"week_id": args[2], "payment_date": args[3], "payment_confirmed": True, "version": args[4]}, args[0], args[1])
                elif method_name == "poll_commands":
                    res = self._get_queue()
                else:
                    res = {"ok": False, "error": "unknown_command"}
                if callback:
                    callback(res)
            except Exception as e:
                if callback:
                    callback({"ok": False, "error": str(e)})
        threading.Thread(target=worker, daemon=True).start()
