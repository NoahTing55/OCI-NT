"""Regression tests for pool release and batch fault isolation (no OCI network)."""
import asyncio
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.models.models import Base, Account
from app.services import liveness


class LivenessPoolTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.engine = create_engine("sqlite:///" + self.tmp.name + "/test.db")
        Base.metadata.create_all(self.engine)
        self.Session = sessionmaker(bind=self.engine)
        with self.Session() as db:
            db.add(Account(name="test", tenancy_ocid="tenancy", user_ocid="user",
                           fingerprint="fp", private_key_enc="encrypted",
                           region="ap-tokyo-1", status="unchecked"))
            db.commit()

    def tearDown(self):
        self.engine.dispose()
        self.tmp.cleanup()

    def test_db_transaction_released_during_network_call(self):
        with self.Session() as db:
            client = SimpleNamespace()
            async def get_user():
                self.assertFalse(db.in_transaction(), "DB connection held during OCI request")
                return SimpleNamespace(status_code=200)
            client.get_user = get_user
            client.get_account_info = AsyncMock(return_value={
                "account_type": "free", "registered_at": None, "tenancy_name": None})
            client.get_tenancy_name = AsyncMock(return_value="tenant")
            client.aclose = AsyncMock()
            with patch.object(liveness, "build_client_for_account", return_value=client), \
                 patch.object(liveness.telegram, "send_message", new_callable=AsyncMock):
                result = asyncio.run(liveness.check_account_liveness(db, 1))
            self.assertEqual(result["status"], "healthy")
            self.assertEqual(db.get(Account, 1).status, "healthy")
            client.aclose.assert_awaited_once()

    def test_transient_401_is_not_saved_as_invalid_key(self):
        with self.Session() as db:
            client = SimpleNamespace()
            responses = iter([401, 200])
            async def get_user():
                return SimpleNamespace(status_code=next(responses))
            client.get_user = get_user
            client.get_account_info = AsyncMock(return_value={
                "account_type": None, "registered_at": None, "tenancy_name": None})
            client.get_tenancy_name = AsyncMock(return_value=None)
            client.aclose = AsyncMock()
            with patch.object(liveness, "build_client_for_account", return_value=client), \\
                 patch.object(liveness.asyncio, "sleep", new_callable=AsyncMock), \\
                 patch.object(liveness.telegram, "send_message", new_callable=AsyncMock):
                result = asyncio.run(liveness.check_account_liveness(db, 1))
            self.assertEqual(result["status"], "healthy")
            self.assertEqual(db.get(Account, 1).status, "healthy")

    def test_one_group_error_does_not_abort_other_groups(self):
        with self.Session() as db:
            db.add(Account(name="other", tenancy_ocid="tenancy", user_ocid="user2",
                           fingerprint="fp", private_key_enc="encrypted",
                           region="ap-tokyo-1", status="unchecked", proxy_id=1))
            # Attach a proxy to satisfy FK where SQLite FK checking is enabled.
            from app.models.models import Proxy
            db.add(Proxy(id=1, name="proxy", scheme="http", host="127.0.0.1", port=8080))
            db.commit()

        async def fake_check(db, account_id):
            if account_id == 1:
                raise RuntimeError("test failure")
            return {"account_id": account_id, "status": "healthy"}
        with self.Session() as db, \
             patch.object(liveness, "SessionLocal", self.Session), \
             patch.object(liveness, "check_account_liveness", side_effect=fake_check):
            result = asyncio.run(liveness.check_all_accounts(db))
        self.assertEqual(len(result), 2)
        self.assertEqual({r["account_id"] for r in result}, {1, 2})
        self.assertEqual(next(r for r in result if r["account_id"] == 1)["status"], "unknown_error")
        self.assertEqual(next(r for r in result if r["account_id"] == 2)["status"], "healthy")


if __name__ == "__main__":
    unittest.main()
