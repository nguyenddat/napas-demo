import base64
import hashlib
import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import MagicMock, patch
from uuid import uuid4
from xml.etree import ElementTree

import banking
import gateway
import httpx
from config import Settings
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi import HTTPException
from fastapi.testclient import TestClient
from security import hash_password
from store import StoreMismatchError, add_customer, connect, save_directory, seed

from database.testing import temporary_database
from main import app, sync_directory


class DemoTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory(prefix="napas-bank-demo-test-")
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        settings = Settings(
            _env_file=None, database_url=self.enterContext(temporary_database()).set(drivername="postgresql").render_as_string(hide_password=False)
        )
        self.settings = settings
        settings.counterparty_banks = ["BANK_B"]
        for target in ["store.get_settings", "main.get_settings", "gateway.get_settings", "banking.get_settings"]:
            mocked = patch(target, return_value=settings)
            mocked.start()
            self.addCleanup(mocked.stop)
        seed()
        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        self.user = {"id": 1, "bank": "BANK_A"}

    def login(self, username: str = "0967231469") -> dict:
        response = self.client.post("/api/login", json={"username": username, "password": "1"})
        self.assertEqual(response.status_code, 200, response.text)
        self.client.headers["X-CSRF-Token"] = response.json()["csrf"]
        return response.json()

    def confirmed(self, data: dict) -> dict:
        response = self.client.post("/api/transfers/otp", json=data)
        self.assertEqual(response.status_code, 200, response.text)
        return {**data, "challenge_id": response.json()["challenge_id"], "otp": response.json()["demo_code"]}

    def payload(self, **changes) -> dict:
        return {
            "request_id": str(uuid4()),
            "account_id": 1,
            "destination_bank": "BANK_B",
            "destination_number": "0867226364",
            "recipient_name": "NGUYEN DINH DAT",
            "amount": 100000,
            "memo": "Kiểm thử <&>",
            **changes,
        }

    def test_directory_sync_replaces_snapshot_only_on_valid_response(self) -> None:
        self.settings.signing_key_file = self.directory / "bank.pem"
        key = Ed25519PrivateKey.generate()
        self.settings.signing_key_file.write_bytes(
            key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
        )
        self.assertEqual(self.client.get("/api/bank").json()["counterparties"], [])
        bank = {"code": "BANK_C", "name": "Ngân hàng C", "status": "ACTIVE"}
        reply = {"participant_id": "BANK_A", "version": "a" * 64, "participants": [bank]}
        with patch("gateway.httpx.Client") as factory:
            post = factory.return_value.__enter__.return_value.post
            request = httpx.Request("POST", "http://gateway.test")
            post.return_value = httpx.Response(200, json=reply, request=request)
            self.assertTrue(sync_directory())
            self.assertEqual(self.client.get("/api/bank").json()["bank_names"], {"BANK_C": "Ngân hàng C"})
            for bad in [{**reply, "participant_id": "BANK_B"}, {**reply, "participants": [bank, bank]}, {"participants": []}]:
                post.return_value = httpx.Response(200, json=bad, request=request)
                self.assertFalse(sync_directory())
            post.side_effect = httpx.ReadTimeout("timeout")
            self.assertFalse(sync_directory())
            self.assertEqual(self.client.get("/api/bank").json()["counterparties"], ["BANK_C"])
            post.side_effect = None
            post.return_value = httpx.Response(200, json={**reply, "participants": []}, request=request)
            self.assertTrue(sync_directory())
            self.assertEqual(self.client.get("/api/bank").json()["counterparties"], [])
            with self.assertRaises(HTTPException) as rejected:
                banking.create_transfer(self.user, self.payload(destination_bank="BANK_C"))
            self.assertEqual(rejected.exception.status_code, 422)

    def test_dual_view_only_allows_local_demo_parent_on_homepage(self) -> None:
        self.assertIn("frame-ancestors 'none';", self.client.get("/").headers["content-security-policy"])
        self.settings.allow_dual_view = True
        self.assertIn("frame-ancestors http://localhost:38100;", self.client.get("/").headers["content-security-policy"])
        self.assertIn("frame-ancestors 'none';", self.client.get("/api/session").headers["content-security-policy"])
        self.assertEqual(self.client.post("/api/logout", headers={"Origin": "http://localhost:38100"}).status_code, 403)

    def test_login_bank_boundary_logout_and_session_expiry(self) -> None:
        self.assertEqual(self.client.get("/api/accounts").status_code, 401)
        for username, password in [("unknown", "1"), ("0967231469", "wrong")]:
            self.assertEqual(self.client.post("/api/login", json={"username": username, "password": password}).status_code, 401)
        self.assertEqual(self.client.post("/api/login", json={"bank": "BANK_B", "username": "0967231469", "password": "x"}).status_code, 422)
        self.assertEqual(
            self.client.get("/api/bank").json(),
            {"code": "BANK_A", "name": "Ngân hàng mô phỏng A", "counterparties": ["BANK_B"], "bank_names": {"BANK_B": "BANK_B"}},
        )
        self.login()
        self.assertEqual([account["number"] for account in self.client.get("/api/accounts").json()], ["0967231469"])
        self.assertIn("HttpOnly", self.client.cookies.jar._cookies["testserver.local"]["/"]["bank_demo_session_bank_a"]._rest)
        self.assertEqual(self.client.post("/api/logout").status_code, 200)
        self.assertEqual(self.client.get("/api/accounts").status_code, 401)
        self.login()
        with connect(write=True) as connection:
            connection.execute("UPDATE sessions SET expires_at=0")
        self.assertEqual(self.client.get("/api/session").status_code, 401)

    def test_add_customer_is_idempotent_and_never_overwrites(self) -> None:
        self.assertTrue(add_customer("0900000999", "NGUYEN DINH DAT", "0900000999", 100_000_000, "1"))
        self.assertFalse(add_customer("0900000999", "Tên khác", "0900000999", 1, "khac"))
        for username, number in [("0900000999", "300001"), ("khac", "0900000999"), ("0967231469", "300002")]:
            with self.assertRaises(StoreMismatchError):
                add_customer(username, "NGUYEN DINH DAT", number, 0, "1")
        with self.assertRaises(ValueError):
            add_customer("moi", "NGUYEN DINH DAT", "12", 0, "1")
        response = self.client.post("/api/login", json={"username": "0900000999", "password": "1"})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["name"], "NGUYEN DINH DAT")
        self.client.headers["X-CSRF-Token"] = response.json()["csrf"]
        accounts = self.client.get("/api/accounts").json()
        self.assertEqual([(account["number"], account["balance"]) for account in accounts], [("0900000999", 100_000_000)])

    def test_csrf_and_cross_origin(self) -> None:
        self.login()
        self.assertEqual(self.client.post("/api/transfers", json=self.payload(), headers={"X-CSRF-Token": "wrong"}).status_code, 403)
        self.assertEqual(self.client.post("/api/logout", headers={"Origin": "https://evil.example"}).status_code, 403)
        self.assertEqual(self.client.post("/api/login", json={}, headers={"Origin": "https://evil.example"}).status_code, 403)

    def test_account_ownership_amount_and_recipient_validation(self) -> None:
        self.login()
        for changes, status in [
            ({"account_id": 2}, 404),
            ({"account_id": 3}, 404),
            ({"amount": 0}, 422),
            ({"amount": -1}, 422),
            ({"amount": 1.1}, 422),
            ({"amount": True}, 422),
            ({"amount": "10"}, 422),
            ({"amount": 100000001}, 409),
            ({"destination_bank": "BANK_A"}, 422),
            ({"destination_bank": "BANK_Z"}, 422),
            ({"destination_bank": "bank b"}, 422),
            ({"recipient_name": ""}, 422),
            ({"status": "SUCCESS"}, 422),
        ]:
            self.assertEqual(self.client.post("/api/transfers/otp", json=self.payload(**changes)).status_code, status, changes)
        self.assertEqual(self.client.post("/api/transfers", json=self.payload()).status_code, 422)
        self.assertEqual(self.client.get("/api/transfers").json(), [])

    def test_received_holds_funds_without_credit_and_retry_is_idempotent(self) -> None:
        self.login()
        data = self.payload()
        with patch("gateway.submit", return_value=("RECEIVED", str(uuid4()), "Chờ xử lý")) as submit:
            data = self.confirmed(data)
            first = self.client.post("/api/transfers", json=data)
            second = self.client.post("/api/transfers", json=data)
            self.assertEqual(first.status_code, 200, first.text)
            self.assertEqual(first.json()["id"], second.json()["id"])
            self.assertEqual(submit.call_count, 1)
            self.assertEqual(self.client.post("/api/transfers", json={**data, "amount": 2}).status_code, 409)
        account = self.client.get("/api/accounts").json()[0]
        self.assertEqual((account["balance"], account["held"], account["available"]), (100000000, 100000, 99900000))
        add_customer("carol", "Lê Chi", "100002", 3000000, "1")
        self.login("carol")
        self.assertEqual(self.client.get("/api/transfers").json(), [])
        self.assertEqual(self.client.get("/api/accounts").json()[0]["balance"], 3000000)

    def test_transfer_requires_single_use_otp_bound_to_content(self) -> None:
        self.login()
        data = self.payload()
        issued = self.client.post("/api/transfers/otp", json=data).json()
        self.assertRegex(issued["demo_code"], r"^[0-9]{6}$")
        with connect() as connection:
            stored = connection.execute("SELECT * FROM otp_challenges WHERE id=%s", (issued["challenge_id"],)).fetchone()
        self.assertNotIn(issued["demo_code"], dict(stored).values())
        wrong = str((int(issued["demo_code"]) + 1) % 1_000_000).zfill(6)
        with patch("gateway.submit", return_value=("RECEIVED", str(uuid4()), "Chờ xử lý")) as submit:
            # Sai mã trừ lượt thử; mã đúng cho nội dung khác hoặc thử thách lạ đều không dùng được.
            sent = {**data, "challenge_id": issued["challenge_id"], "otp": wrong}
            response = self.client.post("/api/transfers", json=sent)
            self.assertEqual((response.status_code, response.json()["detail"]), (422, "Mã OTP không đúng. Bạn còn 4 lần thử."))
            right = {**sent, "otp": issued["demo_code"]}
            self.assertEqual(self.client.post("/api/transfers", json={**right, "amount": 200000}).status_code, 410)
            self.assertEqual(self.client.post("/api/transfers", json={**right, "challenge_id": str(uuid4())}).status_code, 410)
            # Mã đúng tạo đúng một lệnh; gửi lại cùng request_id trả lệnh cũ, mã đã dùng không mở được lệnh mới.
            first = self.client.post("/api/transfers", json=right)
            self.assertEqual(first.status_code, 200, first.text)
            self.assertEqual(self.client.post("/api/transfers", json=right).json()["id"], first.json()["id"])
            self.assertEqual(self.client.post("/api/transfers", json={**right, "request_id": str(uuid4())}).status_code, 410)
            self.assertEqual(submit.call_count, 1)

            # Sai quá 5 lần khóa mã; mã hết hạn cũng bị từ chối.
            other = self.payload()
            issued = self.client.post("/api/transfers/otp", json=other).json()
            wrong = str((int(issued["demo_code"]) + 1) % 1_000_000).zfill(6)
            attempt = {**other, "challenge_id": issued["challenge_id"], "otp": wrong}
            self.assertEqual([self.client.post("/api/transfers", json=attempt).status_code for _ in range(5)], [422, 422, 422, 422, 410])
            self.assertEqual(self.client.post("/api/transfers", json={**attempt, "otp": issued["demo_code"]}).status_code, 410)
            issued = self.client.post("/api/transfers/otp", json=other).json()
            with connect(write=True) as connection:
                connection.execute("UPDATE otp_challenges SET expires_at=0")
            expired = {**other, "challenge_id": issued["challenge_id"], "otp": issued["demo_code"]}
            self.assertEqual(self.client.post("/api/transfers", json=expired).status_code, 410)
            self.assertEqual(submit.call_count, 1)
        self.login("ops")
        self.assertEqual(self.client.post("/api/transfers/otp", json=self.payload()).status_code, 403)

    def test_rejected_releases_hold_unknown_and_crash_keep_hold(self) -> None:
        for status, held in [("REJECTED", 0), ("UNKNOWN", 100000)]:
            with patch("gateway.submit", return_value=(status, None, status)):
                banking.create_transfer(self.user, self.payload())
            self.assertEqual(banking.accounts(1)[0]["held"], held)
        with patch("gateway.submit", side_effect=RuntimeError("crash")):
            data = self.payload()
            with self.assertRaises(RuntimeError):
                banking.create_transfer(self.user, data)
        self.assertEqual(banking.accounts(1)[0]["held"], 200000)
        with patch("gateway.submit") as submit:
            self.assertEqual(banking.create_transfer(self.user, data)["status"], "SUBMITTING")
            submit.assert_not_called()

    def test_concurrent_distinct_requests_cannot_overspend(self) -> None:
        def send(_):
            try:
                return banking.create_transfer(self.user, self.payload(amount=70000000))["status"]
            except HTTPException as error:
                return error.status_code

        with patch("gateway.submit", return_value=("RECEIVED", str(uuid4()), "pending")), ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(send, range(4)))
        self.assertEqual(results.count("RECEIVED"), 1)
        self.assertEqual(results.count(409), 3)
        self.assertEqual(banking.accounts(1)[0]["available"], 30000000)

    def test_concurrent_same_request_calls_gateway_once(self) -> None:
        data = self.payload()
        with patch("gateway.submit", return_value=("RECEIVED", str(uuid4()), "pending")) as submit, ThreadPoolExecutor(max_workers=5) as pool:
            results = list(pool.map(lambda _: banking.create_transfer(self.user, data), range(5)))
        self.assertEqual(len({result["id"] for result in results}), 1)
        self.assertEqual(submit.call_count, 1)
        self.assertEqual(banking.accounts(1)[0]["held"], 100000)

    def test_seed_is_repeatable_and_password_is_hashed(self) -> None:
        with patch("gateway.submit", return_value=("UNKNOWN", None, "unknown")):
            banking.create_transfer(self.user, self.payload())
        with connect(write=True) as connection:
            connection.execute("UPDATE users SET password_hash=%s WHERE username='0867226364'", (hash_password("old"),))
        seed()
        self.assertEqual(self.login("0392035115")["name"], "NGUYEN CHI MINH HIEU")
        account = self.client.get("/api/accounts").json()[0]
        self.assertEqual((account["number"], account["balance"]), ("0392035115", 100_000_000))
        self.login("0867226364")
        self.assertEqual(self.client.get("/api/accounts").json()[0]["number"], "0867226364")
        self.assertEqual(banking.accounts(1)[0]["held"], 100000)
        with connect() as connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM users").fetchone()["count"], 4)
            self.assertEqual([tuple(row.values()) for row in connection.execute("SELECT username FROM staff JOIN users ON id=user_id")], [("ops",)])
            self.assertTrue(connection.execute("SELECT password_hash FROM users WHERE id=1").fetchone()["password_hash"].startswith("scrypt$"))

    def test_store_belongs_to_one_bank(self) -> None:
        other = self.settings.model_copy(update={"bank_code": "BANK_B"})
        with patch("store.get_settings", return_value=other), self.assertRaises(StoreMismatchError):
            seed()

        with patch("store.get_settings", return_value=other), self.assertRaises(StoreMismatchError):
            banking.accounts(1)

    def test_gateway_http_contract_timeout_error_and_xml_escaping(self) -> None:
        with patch("gateway.submit", return_value=("SUBMITTING", None, "test")):
            transfer = banking.create_transfer(self.user, self.payload())
        parsed = ElementTree.fromstring(gateway.build_message(transfer))
        self.assertEqual(parsed.find(".//{" + gateway.NAMESPACE + "}Ustrd").text, "Kiểm thử <&>")
        receipt = str(uuid4())
        response = httpx.Response(
            201,
            json={
                "receipt_id": receipt,
                "status": "RECEIVED",
                "verification_status": "PENDING",
                "message_type": "pacs.008.001.08",
                "message_id": transfer["message_id"],
            },
        )
        for expected, value in [
            ("RECEIVED", response),
            ("REJECTED", httpx.Response(422)),
            ("UNKNOWN", httpx.Response(503)),
            ("UNKNOWN", httpx.Response(201, json={})),
            ("UNKNOWN", httpx.Response(201, json={**response.json(), "receipt_id": 123})),
            ("UNKNOWN", httpx.Response(201, json={**response.json(), "receipt_id": []})),
            ("UNKNOWN", httpx.Response(201, json={**response.json(), "verification_status": "VERIFIED"})),
            ("UNKNOWN", httpx.Response(201, json={**response.json(), "message_id": "different"})),
            ("UNKNOWN", httpx.ReadTimeout("timeout")),
        ]:
            client = MagicMock()
            if isinstance(value, Exception):
                client.post.side_effect = value
            else:
                client.post.return_value = value
            with patch("gateway.httpx.Client") as factory:
                factory.return_value.__enter__.return_value = client
                self.assertEqual(gateway.submit(transfer)[0], expected)
                kwargs = client.post.call_args.kwargs
                self.assertEqual(kwargs["headers"]["X-Participant-ID"], "BANK_A")
                self.assertEqual(kwargs["headers"]["Content-Type"], "application/xml")
                self.assertIn("X-Timestamp", kwargs["headers"])
                self.assertIn("X-Nonce", kwargs["headers"])
                self.assertNotIn("X-Admin-Key", kwargs["headers"])

    def test_clearing_report_only_for_bank_operator_and_signed_by_bank(self) -> None:
        # 1. Khách hàng không xem được báo cáo bù trừ của ngân hàng.
        self.assertEqual(self.login()["role"], "CUSTOMER")
        self.assertEqual(self.client.get("/api/clearing").status_code, 403)
        self.client.post("/api/logout")
        self.assertEqual(self.login("ops")["role"], "OPERATOR")
        self.assertEqual(self.client.get("/api/session").json()["role"], "OPERATOR")
        self.assertEqual(self.client.get("/api/accounts").json(), [])
        # 2. Chưa có khóa ký thì không gửi yêu cầu unsigned.
        with patch("gateway.httpx.Client") as factory:
            self.assertEqual(self.client.get("/api/clearing").status_code, 503)
            factory.assert_not_called()
        key = Ed25519PrivateKey.generate()
        path = self.directory / "bank.pem"
        path.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
        self.settings.signing_key_file = path
        batch_id = str(uuid4())
        report = {"participant_id": "BANK_A", "batches": [{"id": batch_id, "obligation": {"net": -100}}]}
        for status, body, expected in [
            (200, report, 200),
            (200, {**report, "participant_id": "BANK_B"}, 503),
            (404, {}, 404),
            (503, {}, 503),
        ]:
            client = MagicMock()
            client.post.return_value = httpx.Response(status, json=body)
            with patch("gateway.httpx.Client") as factory:
                factory.return_value.__enter__.return_value = client
                response = self.client.get("/api/clearing", params={"batch_id": batch_id} if status == 404 else None)
                self.assertEqual(response.status_code, expected, response.text)
                url, kwargs = client.post.call_args.args[0], client.post.call_args.kwargs
            # 3. Chữ ký phủ đúng path báo cáo và body; gateway lấy danh tính từ chữ ký.
            self.assertTrue(url.endswith("/v1/gateway/clearing-report"))
            headers, content = kwargs["headers"], kwargs["content"]
            envelope = "\n".join(
                ["NAPAS-LOCAL-ED25519-V2", "POST", "/v1/gateway/clearing-report", "BANK_A", headers["X-Timestamp"], headers["X-Nonce"], ""]
                + [hashlib.sha256(content).hexdigest()]
            ).encode()
            key.public_key().verify(base64.b64decode(headers["X-Signature"]), envelope)
            if status == 404:
                self.assertEqual(json.loads(content), {"batch_id": batch_id})
        self.assertEqual(self.client.get("/api/clearing", params={"batch_id": "bad"}).status_code, 422)

    def test_recipient_lookup_is_signed_and_maps_gateway_outcomes(self) -> None:
        body = {"destination_bank": "BANK_B", "account_number": "0867226364"}
        # 1. Chỉ khách hàng đã đăng nhập, có CSRF, tra cứu ngân hàng khác trong danh sách kết nối.
        self.assertEqual(self.client.post("/api/recipient-lookup", json=body).status_code, 401)
        self.login()
        for invalid in [{**body, "destination_bank": "BANK_A"}, {**body, "destination_bank": "BANK_Z"}, {**body, "account_number": "12 34"}]:
            self.assertEqual(self.client.post("/api/recipient-lookup", json=invalid).status_code, 422)
        # 2. Chưa có khóa ký thì không gửi tra cứu unsigned.
        with patch("gateway.httpx.Client") as factory:
            self.assertEqual(self.client.post("/api/recipient-lookup", json=body).status_code, 503)
            factory.assert_not_called()
        key = Ed25519PrivateKey.generate()
        path = self.directory / "bank.pem"
        path.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
        self.settings.signing_key_file = path
        save_directory({"BANK_B": "Ngân hàng B"})
        found = {"participant_id": "BANK_A", **body, "inquiry_id": str(uuid4()), "status": "FOUND", "account_name": "NGUYEN DINH DAT"}
        for status, reply, expected in [
            (200, found, 200),
            (200, {**found, "status": "NOT_FOUND", "account_name": None}, 404),
            (200, {**found, "account_number": "200002"}, 503),
            (200, {**found, "participant_id": "BANK_B"}, 503),
            (409, {}, 409),
            (404, {}, 409),
            (503, {}, 503),
        ]:
            client = MagicMock()
            client.post.return_value = httpx.Response(status, json=reply)
            with patch("gateway.httpx.Client") as factory:
                factory.return_value.__enter__.return_value = client
                response = self.client.post("/api/recipient-lookup", json=body)
            self.assertEqual(response.status_code, expected, response.text)
            if expected == 200:
                self.assertEqual(response.json(), {**body, "account_name": "NGUYEN DINH DAT"})
            # 3. Chữ ký phủ đúng path tra cứu và body; không gửi tên ngân hàng gửi trong body.
            url, kwargs = client.post.call_args.args[0], client.post.call_args.kwargs
            self.assertTrue(url.endswith("/v1/gateway/account-inquiry"))
            headers, content = kwargs["headers"], kwargs["content"]
            self.assertEqual(json.loads(content), body)
            envelope = "\n".join(
                ["NAPAS-LOCAL-ED25519-V2", "POST", "/v1/gateway/account-inquiry", "BANK_A", headers["X-Timestamp"], headers["X-Nonce"], ""]
                + [hashlib.sha256(content).hexdigest()]
            ).encode()
            key.public_key().verify(base64.b64decode(headers["X-Signature"]), envelope)
        # 4. Nhân viên vận hành không dùng chức năng tra cứu của khách hàng.
        self.client.post("/api/logout")
        self.login("ops")
        self.assertEqual(self.client.post("/api/recipient-lookup", json=body).status_code, 403)


if __name__ == "__main__":
    unittest.main()
