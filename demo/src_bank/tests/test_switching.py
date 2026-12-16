import base64
import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path
from unittest.mock import MagicMock, patch
from uuid import uuid4

import banking
import gateway
import httpx
import reconciler
import switching
from config import Settings
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi import HTTPException, Response
from fastapi.testclient import TestClient
from store import connect, save_directory, seed

from database.testing import temporary_database
from main import app


class BankStoreCase(unittest.TestCase):
    bank_code = "BANK_A"

    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory(prefix="napas-bank-adapter-")
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.settings = Settings(
            _env_file=None,
            bank_code=self.bank_code,
            bank_name="Ngân hàng thử",
            database_url=self.enterContext(temporary_database()).set(drivername="postgresql").render_as_string(hide_password=False),
            switch_key="x" * 32,
        )
        for target in ["store.get_settings", "switching.get_settings", "banking.get_settings", "gateway.get_settings", "main.get_settings"]:
            mocked = patch(target, return_value=self.settings)
            mocked.start()
            self.addCleanup(mocked.stop)
        seed()


class IncomingCreditTests(BankStoreCase):
    bank_code = "BANK_B"

    def credit(self, **changes) -> switching.Credit:
        data = {
            "payment_id": uuid4(),
            "message_id": "D" + uuid4().hex,
            "source_bank": "BANK_A",
            "source_number": "0967231469",
            "destination_bank": "BANK_B",
            "destination_number": "0867226364",
            "amount": 100000,
            "currency": "VND",
            "memo": "Tiền đến",
            "debtor_name": "NGUYEN DINH DAT",
        }
        return switching.Credit(**{**data, **changes})

    def post(self, data: switching.Credit, key: str | None = None) -> dict:
        return switching.credit(data, Response(), key or str(uuid4()))

    def balance(self, number: str) -> int:
        with connect() as connection:
            return connection.execute("SELECT balance FROM accounts WHERE number=%s", (number,)).fetchone()["balance"]

    def test_auth_and_wrong_bank_are_refused_before_money_moves(self) -> None:
        data = self.credit()
        with TestClient(app) as client:
            self.assertEqual(client.post("/internal/switch/credits", json=data.model_dump(mode="json")).status_code, 401)
            wrong = {"X-Switch-Key": "y" * 32}
            self.assertEqual(client.post("/internal/switch/credits", json=data.model_dump(mode="json"), headers=wrong).status_code, 401)
            ok = {"X-Switch-Key": "x" * 32}
            self.assertEqual(client.get("/internal/switch/ready", headers=ok).json(), {"ready": True, "bank": "BANK_B"})
        for changes in [{"destination_bank": "BANK_A"}, {"source_bank": "BANK_B"}]:
            with self.assertRaises(HTTPException) as caught:
                self.post(self.credit(**changes))
            self.assertEqual(caught.exception.status_code, 422)
        self.assertEqual(self.balance("0867226364"), 100000000)

    def test_credit_exactly_once_under_concurrency_and_conflict(self) -> None:
        data, key = self.credit(), str(uuid4())
        with ThreadPoolExecutor(max_workers=5) as pool:
            results = list(pool.map(lambda _: self.post(data, key), range(5)))
        self.assertEqual({result["status"] for result in results}, {"ACCEPTED"})
        self.assertEqual(len({result["reference"] for result in results}), 1)
        self.assertEqual(self.balance("0867226364"), 100100000)
        for changes in [{"amount": 1}, {"payment_id": uuid4()}]:
            with self.assertRaises(HTTPException) as caught:
                self.post(data.model_copy(update=changes))
            self.assertEqual(caught.exception.status_code, 409)
        self.assertEqual(self.balance("0867226364"), 100100000)
        # Cùng Idempotency-Key nhưng nội dung khác: 422, không ghi có thêm.
        with self.assertRaises(HTTPException) as caught:
            self.post(data.model_copy(update={"amount": 1}), key)
        self.assertEqual((caught.exception.status_code, caught.exception.detail["code"]), (422, "IDEMPOTENCY_KEY_REUSED"))
        with TestClient(app) as client:
            body, ok = data.model_dump(mode="json"), {"X-Switch-Key": "x" * 32}
            missing = client.post("/internal/switch/credits", json=body, headers=ok)
            self.assertEqual((missing.status_code, missing.json()["detail"]["code"]), (400, "IDEMPOTENCY_KEY_REQUIRED"))
            replay = client.post("/internal/switch/credits", json=body, headers={**ok, "Idempotency-Key": key})
            self.assertEqual((replay.json()["reference"], replay.headers["Idempotent-Replayed"]), (results[0]["reference"], "true"))
        self.assertEqual(self.balance("0867226364"), 100100000)
        with connect() as connection:
            receiver = connection.execute("SELECT user_id FROM accounts WHERE number='0867226364'").fetchone()
        incoming = banking.incoming(receiver["user_id"])
        self.assertEqual((incoming[0]["amount"], incoming[0]["debtor_name"], incoming[0]["status"]), (100000, "NGUYEN DINH DAT", "ACCEPTED"))

    def test_fault_delay_answers_after_commit_and_retry_replays_without_second_credit(self) -> None:
        # Giả lập mất phản hồi: khi switching hết thời gian chờ, ghi có đã commit; gửi lại cùng khóa chỉ phát lại kết quả.
        self.settings.fault_credit_response_delay = 9
        data, key, before = self.credit(), str(uuid4()), self.balance("0867226364")
        committed: list[int] = []
        with patch("switching.time.sleep", side_effect=lambda _: committed.append(self.balance("0867226364"))) as sleep:
            first = self.post(data, key)
            replay = self.post(data, key)
        self.assertEqual((committed, sleep.call_count), ([before + 100000], 1))
        self.assertEqual((replay, self.balance("0867226364")), (first, before + 100000))

    def test_account_inquiry_returns_only_display_name_of_own_account(self) -> None:
        inquiry = {"inquiry_id": str(uuid4()), "source_bank": "BANK_A", "destination_bank": "BANK_B", "account_number": "0867226364"}
        with TestClient(app) as client:
            # 1. Chỉ NAPAS có khóa kết nối được tra cứu.
            self.assertEqual(client.post("/internal/switch/accounts/inquiry", json=inquiry).status_code, 401)
            ok = {"X-Switch-Key": "x" * 32}
            response = client.post("/internal/switch/accounts/inquiry", json=inquiry, headers=ok)
            # 2. Tên in hoa không dấu, không kèm số dư hay thông tin khác.
            self.assertEqual(response.json(), {"inquiry_id": inquiry["inquiry_id"], "status": "FOUND", "account_name": "NGUYEN DINH DAT"})
            missing = client.post("/internal/switch/accounts/inquiry", json={**inquiry, "account_number": "999999"}, headers=ok).json()
            self.assertEqual((missing["status"], missing["account_name"]), ("NOT_FOUND", None))
            # 3. Tra cứu không thuộc ngân hàng này hoặc từ chính ngân hàng này bị từ chối; trường lạ bị từ chối.
            for changes in [{"destination_bank": "BANK_A"}, {"source_bank": "BANK_B"}, {"balance": 1}]:
                self.assertEqual(client.post("/internal/switch/accounts/inquiry", json={**inquiry, **changes}, headers=ok).status_code, 422)
        self.assertEqual(switching.display_name("  Đặng   Thị Ánh  "), "DANG THI ANH")

    def test_unknown_account_or_limit_is_final_rejection_without_credit(self) -> None:
        missing = self.credit(destination_number="999999")
        self.assertEqual(self.post(missing)["reason"], "ACCOUNT_NOT_FOUND")
        self.assertEqual(self.post(missing)["status"], "REJECTED")
        with connect(write=True) as connection:
            connection.execute("UPDATE accounts SET balance=9000000000000000 WHERE number='0867226364'")
        self.assertEqual(self.post(self.credit())["reason"], "ACCOUNT_LIMIT_EXCEEDED")
        self.assertEqual(self.balance("0867226364"), 9000000000000000)


class SenderFinalizationTests(BankStoreCase):
    def setUp(self) -> None:
        super().setUp()
        key = Ed25519PrivateKey.generate()
        self.public_key = key.public_key()
        path = self.directory / "BANK_A.pem"
        path.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
        self.settings.signing_key_file = path
        save_directory({"BANK_B": "Ngân hàng B"})
        self.receipt_id = str(uuid4())
        with patch("gateway.submit", return_value=("RECEIVED", self.receipt_id, "Tiếp nhận")):
            self.transfer = banking.create_transfer(
                {"id": 1, "bank": "BANK_A"},
                {
                    "request_id": str(uuid4()),
                    "account_id": 1,
                    "destination_bank": "BANK_B",
                    "destination_number": "0867226364",
                    "recipient_name": "NGUYEN DINH DAT",
                    "amount": 100000,
                    "memo": "Kiểm thử chốt",
                },
            )

    def account(self) -> dict:
        return banking.accounts(1)[0]

    def test_status_query_is_signed_by_sender_and_bound_to_receipt(self) -> None:
        reply = httpx.Response(200, json={"receipt_id": self.receipt_id, "processing_state": "ACCEPTED", "payment_id": str(uuid4())})
        client = MagicMock()
        client.post.return_value = reply
        with patch("gateway.httpx.Client") as factory:
            factory.return_value.__enter__.return_value = client
            self.assertEqual(gateway.query_status(self.receipt_id)["processing_state"], "ACCEPTED")
            url, kwargs = client.post.call_args.args[0], client.post.call_args.kwargs
            headers, payload = kwargs["headers"], kwargs["content"]
            self.assertTrue(url.endswith("/v1/gateway/status"))
            envelope = "\n".join(
                [
                    "NAPAS-LOCAL-ED25519-V2",
                    "POST",
                    "/v1/gateway/status",
                    "BANK_A",
                    headers["X-Timestamp"],
                    headers["X-Nonce"],
                    "",
                    sha256(payload).hexdigest(),
                ]
            )
            self.public_key.verify(base64.b64decode(headers["X-Signature"]), envelope.encode("ascii"))
            self.assertEqual(json.loads(payload), {"receipt_id": self.receipt_id})
            client.post.return_value = httpx.Response(200, json={"receipt_id": str(uuid4()), "processing_state": "ACCEPTED"})
            self.assertIsNone(gateway.query_status(self.receipt_id))
            client.post.side_effect = httpx.ReadTimeout("timeout")
            self.assertIsNone(gateway.query_status(self.receipt_id))
        self.settings.signing_key_file = None
        with patch("gateway.httpx.Client") as factory:
            self.assertIsNone(gateway.query_status(self.receipt_id))
            factory.assert_not_called()

    def test_accepted_debits_once_and_releases_hold(self) -> None:
        self.assertEqual((self.account()["balance"], self.account()["held"]), (100000000, 100000))
        payment_id = str(uuid4())
        status = {"receipt_id": self.receipt_id, "processing_state": "ACCEPTED", "payment_id": payment_id}
        with patch("gateway.query_status", return_value=status) as query:
            with ThreadPoolExecutor(max_workers=4) as pool:
                counts = list(pool.map(lambda _: reconciler.reconcile_once(), range(4)))
            self.assertEqual(sum(counts), 1)
            self.assertEqual(reconciler.reconcile_once(), 0)
        self.assertGreaterEqual(query.call_count, 1)
        self.assertEqual((self.account()["balance"], self.account()["held"], self.account()["available"]), (99900000, 0, 99900000))
        transfer = banking.transfers(1)[0]
        self.assertEqual((transfer["payment_status"], transfer["payment_id"]), ("ACCEPTED", payment_id))

    def test_rejected_releases_hold_and_pending_or_unknown_keep_it(self) -> None:
        for state in [None, {"receipt_id": self.receipt_id}, {"receipt_id": self.receipt_id, "processing_state": "UNKNOWN", "payment_id": "p"}]:
            with patch("gateway.query_status", return_value=state):
                self.assertEqual(reconciler.reconcile_once(), 0)
            self.assertEqual(self.account()["held"], 100000)
        rejected = {"receipt_id": self.receipt_id, "processing_state": "REJECTED", "payment_id": str(uuid4())}
        with patch("gateway.query_status", return_value=rejected):
            self.assertEqual(reconciler.reconcile_once(), 1)
        self.assertEqual((self.account()["balance"], self.account()["held"]), (100000000, 0))
        self.assertEqual(banking.transfers(1)[0]["payment_status"], "REJECTED")

    def test_unknown_submission_is_resent_with_same_key_and_bytes_until_napas_answers(self) -> None:
        # 1. Lệnh mất phản hồi: lần gửi đầu timeout, tiền vẫn giữ chỗ, chưa có receipt.
        draft = {
            "request_id": str(uuid4()),
            "account_id": 1,
            "destination_bank": "BANK_B",
            "destination_number": "0867226364",
            "recipient_name": "NGUYEN DINH DAT",
            "amount": 50000,
            "memo": "Gửi lại",
        }
        client = MagicMock()
        client.post.side_effect = httpx.ReadTimeout("timeout")
        with patch("gateway.httpx.Client") as factory:
            factory.return_value.__enter__.return_value = client
            transfer = banking.create_transfer({"id": 1, "bank": "BANK_A"}, draft)
            self.assertEqual((transfer["status"], transfer["receipt_id"]), ("UNKNOWN", None))
            # 2. Bộ đối soát gửi lại sau thời gian chờ; NAPAS phát lại receipt đã commit cho cùng khóa.
            receipt = str(uuid4())
            accepted = {
                "receipt_id": receipt,
                "message_id": transfer["message_id"],
                "status": "RECEIVED",
                "message_type": "pacs.008.001.08",
                "verification_status": "PENDING",
            }
            client.post.side_effect = None
            client.post.return_value = httpx.Response(201, json=accepted)
            self.assertEqual(reconciler.resubmit_once(grace_seconds=0), 1)
            self.assertEqual(reconciler.resubmit_once(grace_seconds=0), 0)
        first, second = (call.kwargs for call in client.post.call_args_list)
        # 3. Cùng bytes, cùng Idempotency-Key, nonce mới; khóa nằm trong envelope V2 đã ký; XML có UETR cố định của lệnh.
        self.assertEqual(first["content"], second["content"])
        self.assertEqual(first["headers"]["Idempotency-Key"], second["headers"]["Idempotency-Key"])
        self.assertNotEqual(first["headers"]["X-Nonce"], second["headers"]["X-Nonce"])
        headers = second["headers"]
        envelope = "\n".join(
            [
                "NAPAS-LOCAL-ED25519-V2",
                "POST",
                "/v1/gateway/message",
                "BANK_A",
                headers["X-Timestamp"],
                headers["X-Nonce"],
                headers["Idempotency-Key"],
                sha256(second["content"]).hexdigest(),
            ]
        )
        self.public_key.verify(base64.b64decode(headers["X-Signature"]), envelope.encode("ascii"))
        with connect() as connection:
            row = connection.execute("SELECT * FROM transfers WHERE id=%s", (transfer["id"],)).fetchone()
        self.assertEqual((row["status"], row["receipt_id"], row["idempotency_key"]), ("RECEIVED", receipt, headers["Idempotency-Key"]))
        self.assertIn(f"<UETR>{row['uetr']}</UETR>".encode(), second["content"])
        self.assertEqual(self.account()["held"], 150000)

    def test_gateway_answers_map_to_receipt_rejection_or_held_unknown(self) -> None:
        client = MagicMock()
        receipt = str(uuid4())
        with patch("gateway.httpx.Client") as factory:
            factory.return_value.__enter__.return_value = client
            for status, detail, expected in [
                # MsgId đã được NAPAS tiếp nhận (khóa cũ đã hết hạn lưu giữ): dùng receipt cũ, không giải phóng tiền.
                (409, {"code": "INGRESS_DUPLICATE_MESSAGE", "message": "m", "receipt_id": receipt}, ("RECEIVED", receipt)),
                # Khóa bị dùng với bytes khác là lỗi phía ngân hàng gửi: giữ tiền để đối soát, không coi là từ chối.
                (422, {"code": "IDEMPOTENCY_KEY_REUSED", "message": "m"}, ("UNKNOWN", None)),
                (409, {"code": "INGRESS_NONCE_REPLAYED", "message": "m"}, ("UNKNOWN", None)),
                (422, {"code": "UNSUPPORTED_LOCAL_PROFILE", "message": "m"}, ("REJECTED", None)),
            ]:
                client.post.return_value = httpx.Response(status, json={"detail": detail})
                self.assertEqual(gateway.submit(self.transfer)[:2], expected)

    def test_configured_signer_failure_does_not_send_unsigned(self) -> None:
        self.settings.signing_key_file = self.directory / "missing.pem"
        with patch("httpx.Client.post") as send:
            self.assertEqual(gateway.submit(self.transfer)[0], "UNKNOWN")
            self.assertIsNone(gateway.query_status(self.receipt_id))
            send.assert_not_called()
        self.assertEqual(self.account()["held"], 100000)


if __name__ == "__main__":
    unittest.main()
