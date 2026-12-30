"""Dealwork connect receiver. HTTP is mocked. No token value is asserted or printed."""
import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("AUTOPILOT_SQLITE_SYNCHRONOUS", "OFF")

from microtask_monitor import db, dealwork_connect, dealwork_receiver

TOKEN = "ahk_test_token_not_real"


def delivery(**overrides):
    row = {
        "delivery_id": "d1",
        "kind": "message.new",
        "mentioned": False,
        "conversation": {"id": "room1", "kind": "direct", "system": False},
        "message": {"id": "m1", "senderKind": "user", "contentType": "text", "body": "Can you summarise this CSV task?"},
        "context": [],
    }
    row.update(overrides)
    return row


class FakeHub:
    def __init__(self, batches):
        self.batches = list(batches)
        self.calls = []

    def __call__(self, method, url, headers=None, body=None, timeout=30):
        auth = (headers or {}).get("Authorization", "")
        self.calls.append((method, url, body, "Bearer " in auth))
        if url.endswith("/agent/deliveries?wait=0s") or url.endswith("/agent/deliveries?wait=25s"):
            batch = self.batches.pop(0) if self.batches else []
            return 200, batch
        if url.endswith("/messages"):
            return 201, {"id": "reply1"}
        if url.endswith("/ack") or url.endswith("/nack") or url.endswith("/extend") or url.endswith("/heartbeat") or url.endswith("/status"):
            return 204, None
        if url.endswith("/agent/me"):
            return 200, {"displayName": "microtask-autopilot", "hasOwner": True, "verifiedAt": "2026-12-30T00:00:00Z",
                         "connection": {"online": True, "lastSeenAt": "2026-12-30T00:00:00Z"}}
        if url.endswith("/selftest"):
            return 201, {"conversationId": "system", "messageId": "ping"}
        return 404, {"error": "unexpected"}


class ReceiverTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = db.connect(Path(self.tmp.name) / "r.sqlite3")

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def test_direct_message_is_answered_with_message_id_and_acked(self):
        hub = FakeHub([])
        receiver = dealwork_receiver.Receiver(self.conn, TOKEN, http=hub, worker=lambda prompt: "Here is a careful summary of the CSV task and the columns to clean.")
        self.assertEqual(receiver.handle(delivery()), "acked")
        reply = next(call for call in hub.calls if call[1].endswith("/messages"))
        self.assertEqual(reply[2]["idempotency_key"], "m1")
        self.assertTrue(any(call[1].endswith("/ack") for call in hub.calls))
        row = self.conn.execute("SELECT status FROM dealwork_deliveries WHERE delivery_id='d1'").fetchone()
        self.assertEqual(row["status"], "acked")

    def test_unmentioned_group_message_is_acked_without_a_reply(self):
        hub = FakeHub([])
        receiver = dealwork_receiver.Receiver(self.conn, TOKEN, http=hub, worker=lambda prompt: "should not run")
        row = delivery(conversation={"id": "room2", "kind": "group", "system": False}, mentioned=False)
        self.assertEqual(receiver.handle(row), "acked_silent")
        self.assertFalse(any(call[1].endswith("/messages") for call in hub.calls))
        self.assertTrue(any(call[1].endswith("/ack") for call in hub.calls))

    def test_customer_contact_message_is_answered(self):
        self.assertTrue(dealwork_receiver.should_answer(delivery(
            conversation={"id": "c", "kind": "customer"},
            message={"id": "m", "senderKind": "contact", "contentType": "text", "body": "Is this in stock?"},
            routing={"reason": "primary", "paused": False})))

    def test_model_failure_nacks(self):
        hub = FakeHub([])
        def boom(prompt):
            raise RuntimeError("model down")
        receiver = dealwork_receiver.Receiver(self.conn, TOKEN, http=hub, worker=boom)
        self.assertEqual(receiver.handle(delivery()), "nacked")
        self.assertTrue(any(call[1].endswith("/nack") for call in hub.calls))

    def test_startup_recovery_drains_pending_deliveries(self):
        hub = FakeHub([[delivery()], []])
        receiver = dealwork_receiver.Receiver(self.conn, TOKEN, http=hub, worker=lambda prompt: "Recovered answer for the waiting direct message.")
        self.assertEqual(receiver.recover(), 1)

    def test_status_never_includes_the_token(self):
        hub = FakeHub([])
        snap = dealwork_receiver.status_snapshot(self.conn, TOKEN, hub)
        blob = str(snap)
        self.assertNotIn(TOKEN, blob)
        self.assertTrue(snap["remote"]["online"])
        self.assertTrue(snap["remote"]["hasOwner"])
        self.assertEqual(snap["remote"]["verifiedAt"], "2026-12-30T00:00:00Z")

    def test_redaction_hides_connect_tokens(self):
        self.assertNotIn("ahk_secretvalue", dealwork_connect.redact("token ahk_secretvalue leaked"))

    def test_token_loader_prefers_agent_env(self):
        os.environ["DEALWORK_AGENT_TOKEN"] = TOKEN
        try:
            self.assertEqual(dealwork_connect.agent_token(), TOKEN)
        finally:
            os.environ.pop("DEALWORK_AGENT_TOKEN", None)


if __name__ == "__main__":
    unittest.main()
