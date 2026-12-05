"""Тесты исходящей очереди: дни сотрудника доезжают до сервера, повторы и конфликты.

Запуск: python tools/test_outbox.py
Сеть не нужна: транспорт подменяется обработчиком, повторяющим логику code.gs.
"""
import os
import shutil
import sys
import uuid
import datetime as dt
import unittest
from contextlib import contextmanager

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "core"))
# На ветке android-backup-v1 клиент синхронизации лежит в android/, ядра — в core/.
sys.path.insert(0, os.path.join(ROOT, "android"))
sys.path.insert(0, HERE)

import fake_requests  # noqa: E402
sys.modules.setdefault("requests", fake_requests)

from mock_server import MockServer  # noqa: E402
from timecard_core import Storage, DayEntry  # noqa: E402
import sync_client as sc  # noqa: E402

TOKEN = "test-token"
EMP_ID = "emp-1"
EMP_TOKEN = "emp-token"
DEVICE = "device-1"

# Тестовые базы кладём в рабочую папку: системный %TEMP% может быть недоступен sqlite.
TMP_ROOT = os.path.join(ROOT, "_tmp_tests")


def _seed_days(db, count=24):
    """Ровно те дни, которые «потерялись» у Ани: октябрь + ноябрь."""
    dates = []
    d = dt.date(2026, 10, 19)
    while len(dates) < count:
        if d.weekday() < 5:
            dates.append(d)
        d += dt.timedelta(days=1)
    for day in dates:
        db.save_day(DayEntry(date=day.isoformat(), start=480, end=1020, works="тест",
                             rate=125.0, extra_rate=0.0), commit=False)
    db.commit()
    return len(dates)


class OutboxTests(unittest.TestCase):
    def setUp(self):
        os.makedirs(TMP_ROOT, exist_ok=True)
        # Обычный os.makedirs, а не mkdtemp: mkdtemp ставит урезанные права,
        # и sqlite не может открыть файл под ограниченным токеном.
        self.tmp = os.path.join(TMP_ROOT, "case-%s" % uuid.uuid4().hex[:12])
        os.makedirs(self.tmp, exist_ok=True)
        self.db = Storage(os.path.join(self.tmp, "timecard.db"))
        self.days = _seed_days(self.db)
        self.dev_file = os.path.join(self.tmp, "device_id.txt")
        with open(self.dev_file, "w", encoding="utf-8") as f:
            f.write(DEVICE)
        self.client = sc.SyncClient("http://test/exec", TOKEN, self.dev_file)
        self.client.set_credentials(EMP_ID, EMP_TOKEN)

    def tearDown(self):
        fake_requests.use_transport(None)
        self.db.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    @contextmanager
    def _server(self, **kwargs):
        srv = MockServer(api_token=TOKEN, employee_id=EMP_ID,
                         employee_token=EMP_TOKEN, device_id=DEVICE, **kwargs)
        fake_requests.use_transport(srv.transport)
        try:
            yield srv
        finally:
            fake_requests.use_transport(None)

    def _reset_delays(self):
        self.db.conn.execute("UPDATE outbox SET next_try=0")
        self.db.conn.commit()

    def test_backfill_sends_every_local_day(self):
        with self._server() as srv:
            self.assertEqual(self.db.backfill_outbox(EMP_ID), self.days)
            res = self.client.flush_outbox(self.db)
            self.assertEqual(res["sent"], self.days)
            self.assertEqual(res["retried"], 0)
            self.assertEqual(self.db.outbox_size(), 0)
            self.assertEqual(len(srv.state.received), self.days)
            statuses = [r["sync_status"] for r in
                        self.db.conn.execute("SELECT sync_status FROM days")]
            self.assertTrue(all(s == "synced" for s in statuses))

    def test_same_day_queued_once(self):
        entry = self.db.load_day("2026-10-19")
        self.db.queue_day(entry, EMP_ID)
        self.db.queue_day(entry, EMP_ID)
        self.assertEqual(self.db.outbox_size(), 1)

    def test_busy_is_retried_and_nothing_is_lost(self):
        with self._server() as srv:
            srv.state.busy_left = 2
            self.db.backfill_outbox(EMP_ID)
            res = self.client.flush_outbox(self.db)
            self.assertEqual(res["retried"], 2)
            self.assertEqual(res["sent"], self.days - 2)
            self.assertEqual(self.db.outbox_size(), 2)
            self._reset_delays()
            res2 = self.client.flush_outbox(self.db)
            self.assertEqual(res2["sent"], 2)
            self.assertEqual(self.db.outbox_size(), 0)
            self.assertEqual(len(srv.state.received), self.days)

    def test_network_error_is_retried(self):
        def broken(method, url, payload):
            raise fake_requests.ConnectionError("нет сети")

        fake_requests.use_transport(broken)
        self.db.backfill_outbox(EMP_ID)
        res = self.client.flush_outbox(self.db)
        self.assertEqual(res["retried"], self.days)
        self.assertEqual(self.db.outbox_size(), self.days)
        with self._server() as srv:
            self._reset_delays()
            res2 = self.client.flush_outbox(self.db)
            self.assertEqual(res2["sent"], self.days)
            self.assertEqual(len(srv.state.received), self.days)

    def test_conflict_bumps_version_and_resends(self):
        with self._server() as srv:
            date = "2026-10-19"
            srv.state.days[date] = {"version": 10, "payload": {}}
            self.db.backfill_outbox(EMP_ID)
            res = self.client.flush_outbox(self.db)
            self.assertGreaterEqual(res["retried"], 1)
            row = self.db.outbox_by_key(date)
            self.assertEqual(row["version"], 11)
            self.assertEqual(self.db.get_day_version(date), 11)
            self._reset_delays()
            self.client.flush_outbox(self.db)
            self.assertEqual(srv.state.days[date]["version"], 11)
            self.assertIsNone(self.db.outbox_by_key(date))

    def test_conflict_without_flag_adopts_server(self):
        """Старый сервер не присылает current_approved — его состояние главнее."""
        with self._server() as srv:
            date = "2026-10-21"
            srv.state.days[date] = {"version": 3, "payload": {}}
            srv.state.old_server = True
            self.db.backfill_outbox(EMP_ID)
            res = self.client.flush_outbox(self.db)
            self.assertEqual(res["rejected"], 0)
            self.assertIsNone(self.db.outbox_by_key(date))
            self.assertEqual(srv.state.days[date]["version"], 3)

    def test_approved_conflict_is_not_overwritten(self):
        with self._server() as srv:
            date = "2026-10-20"
            srv.state.days[date] = {"version": 7,
                                    "payload": {"entry": {"approved_at": "2026-10-21T10:00:00"}}}
            self.db.backfill_outbox(EMP_ID)
            res = self.client.flush_outbox(self.db)
            self.assertEqual(res["rejected"], 0)
            self.assertIsNone(self.db.outbox_by_key(date))
            self.assertEqual(srv.state.days[date]["version"], 7)
            self.assertEqual(self.db.day_sync_status(date), "synced")

    def test_timeout_policy_write_vs_poll(self):
        """Боевые команды ждут 30 с (сервер просыпается), опрос — 15 с."""
        write_timeouts, poll_timeouts = [], []

        def fake_post(url, json=None, timeout=15):
            write_timeouts.append(timeout)
            return fake_requests._DictResponse({"ok": True, "status": "synced"})

        def fake_get(url, params=None, timeout=15):
            poll_timeouts.append(timeout)
            return fake_requests._DictResponse({"ok": True, "items": []})

        original_post, original_get = fake_requests.post, fake_requests.get
        fake_requests.post, fake_requests.get = fake_post, fake_get
        try:
            self.db.backfill_outbox(EMP_ID)
            self.client.flush_outbox(self.db)
            self.client._get_queue()
        finally:
            fake_requests.post, fake_requests.get = original_post, original_get
        self.assertTrue(write_timeouts)
        self.assertEqual(set(write_timeouts), {30})
        self.assertEqual(poll_timeouts, [15])

    def test_permanent_rejection_marks_day(self):
        with self._server() as srv:
            srv.state.permanent_error = "device not linked to employee"
            self.db.backfill_outbox(EMP_ID)
            res = self.client.flush_outbox(self.db)
            self.assertEqual(res["rejected"], self.days)
            self.assertEqual(self.db.outbox_size(), 0)
            statuses = [r["sync_status"] for r in
                        self.db.conn.execute("SELECT sync_status FROM days")]
            self.assertTrue(all(s == "rejected" for s in statuses))

    def test_force_resend_includes_synced_but_not_approved(self):
        self.db.mark_approved("2026-10-19")              # одобрен и synced
        self.db.set_day_sync_status("2026-10-20", "synced")  # ошибочно помечен отправленным
        queued = self.db.force_backfill_outbox(EMP_ID)
        self.assertEqual(queued, self.days - 1)
        self.assertIsNone(self.db.outbox_by_key("2026-10-19"))
        self.assertIsNotNone(self.db.outbox_by_key("2026-10-20"))

    def test_queue_rows_of_previous_account_are_not_sent(self):
        """После смены аккаунта старая очередь не должна уйти новому сотруднику."""
        entry = self.db.load_day("2026-10-19")
        self.db.queue_day(entry, "previous-employee")
        with self._server() as srv:
            res = self.client.flush_outbox(self.db)
            self.assertEqual(srv.state.received, [])
            self.assertEqual(res["sent"], 0)
            self.assertEqual(self.db.outbox_size(), 0)

    def test_wipe_account_data_clears_days_queue_and_payments(self):
        self.db.set_received(dt.date(2026, 10, 19), "2026-10-25")
        self.db.queue_day(self.db.load_day("2026-10-19"), EMP_ID)
        self.db.wipe_account_data()
        self.assertEqual(self.db.count_days(), 0)
        self.assertEqual(self.db.outbox_size(), 0)
        self.assertEqual(self.db.received_on(dt.date(2026, 10, 19)), "")

    def test_approved_days_are_not_requeued(self):
        self.db.mark_approved("2026-10-19")
        self.assertEqual(self.db.backfill_outbox(EMP_ID), self.days - 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
