"""Проверка порядка источников настроек сервера: файл → окружение → сборка."""
import json
import os
import sys
import uuid
import shutil
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "core"))

import sync_config  # noqa: E402

TMP_ROOT = os.path.join(ROOT, "_tmp_tests")


class SyncConfigTests(unittest.TestCase):
    def setUp(self):
        os.makedirs(TMP_ROOT, exist_ok=True)
        self.tmp = os.path.join(TMP_ROOT, "cfg-%s" % uuid.uuid4().hex[:12])
        self.mod_dir = os.path.join(self.tmp, "mod")
        os.makedirs(self.mod_dir, exist_ok=True)
        self.path = os.path.join(self.tmp, "sync_config.json")
        self._env = {k: os.environ.get(k) for k in ("TABEL_SYNC_URL", "TABEL_SYNC_TOKEN")}
        for k in self._env:
            os.environ.pop(k, None)
        with open(os.path.join(self.mod_dir, "sync_secret.py"), "w", encoding="utf-8") as f:
            f.write('SYNC_API_URL = "embedded-url"\nSYNC_API_TOKEN = "embedded-token"\n')
        sys.path.insert(0, self.mod_dir)
        sys.modules.pop("sync_secret", None)

    def tearDown(self):
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        sys.modules.pop("sync_secret", None)
        try:
            sys.path.remove(self.mod_dir)
        except ValueError:
            pass
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_file_wins_over_env_and_build(self):
        sync_config.save_sync_config("file-url", "file-token", self.path)
        os.environ["TABEL_SYNC_URL"] = "env-url"
        os.environ["TABEL_SYNC_TOKEN"] = "env-token"
        self.assertEqual(sync_config.load_sync_config(self.path), ("file-url", "file-token"))

    def test_env_wins_over_build(self):
        os.environ["TABEL_SYNC_URL"] = "env-url"
        os.environ["TABEL_SYNC_TOKEN"] = "env-token"
        self.assertEqual(sync_config.load_sync_config(self.path), ("env-url", "env-token"))

    def test_build_secret_is_used_by_default(self):
        self.assertEqual(sync_config.load_sync_config(self.path),
                         ("embedded-url", "embedded-token"))

    def test_missing_config_means_not_configured(self):
        sys.path.remove(self.mod_dir)
        sys.modules.pop("sync_secret", None)
        url, token = sync_config.load_sync_config(self.path)
        self.assertFalse(sync_config.is_configured(url, token))

    def test_saved_file_is_valid_json(self):
        sync_config.save_sync_config("u", "t", self.path)
        with open(self.path, encoding="utf-8") as f:
            self.assertEqual(json.load(f), {"url": "u", "token": "t"})


if __name__ == "__main__":
    unittest.main(verbosity=2)
