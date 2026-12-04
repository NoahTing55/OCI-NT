"""无需真实 OCI API/Redis 的批量导入回归测试。"""
import asyncio
import unittest
from unittest.mock import patch

from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api import accounts
from app.models.models import Account, Base
from app.schemas.schemas import BatchImportItem, BatchImportRequest
from app.workers.account_tasks import detect_imported_account
from app.workers.celery_app import celery


CONFIG = (
    "[DEFAULT]\\n"
    "user=ocid1.user.oc1..test\\n"
    "fingerprint=aa:bb:cc\\n"
    "tenancy=ocid1.tenancy.oc1..test\\n"
    "region=us-phoenix-1\\n"
)
PEM = "-----BEGIN PRIVATE KEY-----\\nTEST ONLY\\n-----END PRIVATE KEY-----"


def request(*names):
    return BatchImportRequest(accounts=[
        BatchImportItem(name=name, config_text=CONFIG, private_key=PEM)
        for name in names
    ])


class ImportTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine(
            "sqlite://", connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        Base.metadata.create_all(self.engine)
        self.db = sessionmaker(bind=self.engine)()

    def tearDown(self):
        self.db.close()
        self.engine.dispose()

    def run_import(self, *names):
        return asyncio.run(accounts.batch_import_accounts(request(*names), self.db))

    def count_accounts(self):
        return self.db.scalar(select(func.count()).select_from(Account))

    def test_task_is_registered(self):
        self.assertIn("accounts.detect_imported", celery.tasks)

    def test_success_returns_without_oci_lookup_and_duplicate_is_skipped(self):
        with patch.object(accounts, "encrypt_text", return_value="encrypted"), \\
             patch.object(detect_imported_account, "delay") as enqueue, \\
             patch.object(accounts, "_auto_detect_account_info", side_effect=AssertionError("network called")):
            first = self.run_import("")
            self.assertEqual(len(first.created), 1)
            self.assertEqual(first.failed, [])
            enqueue.assert_called_once_with(first.created[0])
            second = self.run_import("")
            self.assertEqual(second.created, [])
            self.assertEqual(second.skipped, first.created)
            self.assertEqual(self.count_accounts(), 1)

    def test_queue_failure_does_not_undo_saved_account(self):
        with patch.object(accounts, "encrypt_text", return_value="encrypted"), \\
             patch.object(detect_imported_account, "delay", side_effect=RuntimeError("broker unavailable")):
            result = self.run_import("test")
            self.assertEqual(len(result.created), 1)
            self.assertEqual(result.queue_failed, result.created)
            self.assertEqual(result.failed, [])
            self.assertEqual(self.count_accounts(), 1)

    def test_parse_failure_does_not_abort_other_items(self):
        bad = BatchImportItem(name="broken", config_text="[DEFAULT]\\nuser=no", private_key=PEM)
        good = BatchImportItem(name="good", config_text=CONFIG, private_key=PEM)
        payload = BatchImportRequest(accounts=[bad, good])
        with patch.object(accounts, "encrypt_text", return_value="encrypted"), \\
             patch.object(detect_imported_account, "delay"):
            res = asyncio.run(accounts.batch_import_accounts(payload, self.db))
        self.assertEqual(len(res.failed), 1)
        self.assertEqual(len(res.created), 1)
        self.assertEqual(self.count_accounts(), 1)


if __name__ == "__main__":
    unittest.main()
