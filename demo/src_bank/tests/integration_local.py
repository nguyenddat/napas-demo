import argparse
import base64
import os
import socket
import subprocess
import sys
import tempfile
import time
from contextlib import ExitStack
from pathlib import Path
from uuid import uuid4

import httpx
from cryptography.hazmat.primitives import serialization
from sqlalchemy import text as sql

# Chỉ kịch bản tích hợp dựng cả hệ thống NAPAS mới dùng hạ tầng database NAPAS; mã ngân hàng demo không import phần này.
from database.session import create_database_engine
from database.testing import temporary_database

ROOT = Path(__file__).resolve().parents[3]


def add_idempotency_key(request: httpx.Request) -> None:
    # Lệnh quản trị/cổng thành viên mới không đặt khóa tường minh nhận Idempotency-Key riêng.
    if request.method in {"POST", "PATCH"} and "idempotency-key" not in request.headers:
        request.headers["Idempotency-Key"] = str(uuid4())


KEYED = {"request": [add_idempotency_key]}


def confirm(client: httpx.Client, data: dict) -> dict:
    # Lệnh chuyển cần OTP; demo nhận mã qua kênh tin nhắn mô phỏng trong phản hồi phát mã.
    draft = {key: value for key, value in data.items() if key not in {"challenge_id", "otp"}}
    issued = client.post("/api/transfers/otp", json=draft)
    assert issued.status_code == 200, issued.text
    return {**draft, "challenge_id": issued.json()["challenge_id"], "otp": issued.json()["demo_code"]}


def free_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


def wait_for_server(url: str, process: subprocess.Popen) -> None:
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError("Tiến trình HTTP kết thúc trước khi sẵn sàng.")
        try:
            if httpx.get(url, timeout=0.5, trust_env=False).status_code == 200:
                return
        except httpx.HTTPError:
            time.sleep(0.1)
    raise RuntimeError("Quá thời gian chờ HTTP local.")


def run(*, serve: bool = False) -> None:
    with tempfile.TemporaryDirectory(prefix="napas-bank-http-") as temporary, ExitStack() as stack:
        directory = Path(temporary)
        # Database NAPAS là PostgreSQL tạm cho lần chạy; ngân hàng dùng PostgreSQL tạm khác.
        database_url = stack.enter_context(temporary_database())
        central = create_database_engine(database_url)
        stack.callback(central.dispose)
        gateway_port, demo_port, participants_port = free_port(), free_port(), free_port()
        while len({gateway_port, demo_port, participants_port}) != 3:
            gateway_port, demo_port, participants_port = free_port(), free_port(), free_port()
        lookup_key = uuid4().hex + uuid4().hex
        admin_key = uuid4().hex + uuid4().hex
        environment = {
            **{key: value for key, value in os.environ.items() if not key.startswith(("NAPAS_", "BANK_DEMO_"))},
            "PYTHONIOENCODING": "utf-8",
            "NAPAS_DATABASE_URL": database_url.render_as_string(hide_password=False),
            "NAPAS_HOST": "127.0.0.1",
            "NAPAS_PORT": str(gateway_port),
            # Kịch bản demo legacy UNSIGNED có chủ ý: chỉ kiểm tra hai bên ACTIVE, không phải xác thực ngân hàng.
            "NAPAS_LOCAL_SIGNED_INGRESS": "false",
            "NAPAS_PARTICIPANTS_URL": f"http://127.0.0.1:{participants_port}",
            "NAPAS_PARTICIPANTS_LOOKUP_KEY": lookup_key,
            "NAPAS_PARTICIPANTS_GATEWAY_LOOKUP_KEY": lookup_key,
            "NAPAS_PARTICIPANTS_ADMIN_KEY": admin_key,
            "NAPAS_PARTICIPANTS_ALLOW_ADMIN_KEY_EXPORT": "true",
            "NAPAS_PARTICIPANTS_HOST": "127.0.0.1",
            "NAPAS_PARTICIPANTS_PORT": str(participants_port),
            "BANK_DEMO_BANK_CODE": "BANK_A",
            "BANK_DEMO_COUNTERPARTY_BANKS": '["BANK_B"]',
            "BANK_DEMO_DATABASE_URL": stack.enter_context(temporary_database()).set(drivername="postgresql").render_as_string(hide_password=False),
            "BANK_DEMO_GATEWAY_URL": f"http://127.0.0.1:{gateway_port}",
            "BANK_DEMO_GATEWAY_TIMEOUT": "3",
            "BANK_DEMO_HOST": "127.0.0.1",
            "BANK_DEMO_PORT": str(demo_port),
            "BANK_DEMO_SECURE_COOKIE": "false",
        }
        # 1. Chỉ migrate và seed hai kho tạm, không chạm DB đang dùng.
        subprocess.run(
            [sys.executable, "-m", "alembic", "-c", "database/alembic.ini", "upgrade", "head"],
            cwd=ROOT,
            env=environment,
            check=True,
            capture_output=True,
            timeout=30,
        )
        subprocess.run(
            [sys.executable, "main.py", "--seed"], cwd=ROOT / "demo/src_bank", env=environment, check=True, capture_output=True, timeout=15
        )
        processes = []
        try:
            for folder in [ROOT / "services/gateway", ROOT / "demo/src_bank", ROOT / "services/participants"]:
                log = stack.enter_context((directory / (folder.name + ".log")).open("w", encoding="utf-8"))
                processes.append(subprocess.Popen([sys.executable, "main.py"], cwd=folder, env=environment, stdout=log, stderr=log))
            wait_for_server(f"http://127.0.0.1:{gateway_port}/health", processes[0])
            base_url = f"http://127.0.0.1:{demo_port}"
            wait_for_server(base_url + "/api/bank", processes[1])
            participants_url = f"http://127.0.0.1:{participants_port}"
            wait_for_server(participants_url + "/health", processes[2])
            with httpx.Client(base_url=participants_url, headers={"X-Admin-Key": admin_key}, timeout=10, trust_env=False, event_hooks=KEYED) as admin:
                # 2. Tạo hai thành viên giả trên DB tạm, không gọi KMS hoặc dùng credential thật.
                for code in ["BANK_A", "BANK_B"]:
                    application = admin.post(
                        "/v1/membership-applications",
                        json={
                            "legal_name": code,
                            "registration_number": code,
                            "representative_name": "Demo",
                            "technical_contact_name": "Demo",
                            "technical_contact_email": "demo@example.test",
                            "document_refs": ["demo"],
                        },
                    )
                    assert application.status_code == 201
                    approved = admin.post(
                        f"/v1/membership-applications/{application.json()['id']}/approve", json={"participant_code": code, "reason": "Demo"}
                    )
                    assert approved.status_code == 201
                    assert admin.patch(f"/v1/participants/{code}/status", json={"status": "ACTIVE", "reason": "Demo"}).status_code == 409
                    password = uuid4().hex + uuid4().hex
                    assert admin.put(f"/v1/member/credentials/{code}", json={"password": password}).status_code == 200
                    with httpx.Client(
                        base_url=participants_url, headers={"Origin": "http://localhost:3000"}, trust_env=False, event_hooks=KEYED
                    ) as member:
                        login = member.post("/v1/member/login", json={"code": code, "password": password})
                        assert login.status_code == 200
                        # Cookie portal có path /api/member; client trực tiếp chuyển cookie rõ ràng cho API nội bộ.
                        member.headers["Cookie"] = "napas_member_session=" + login.cookies["napas_member_session"]
                        challenge = member.post("/v1/member/key-registration/challenge")
                        assert challenge.status_code == 200, challenge.text
                        text = challenge.json()["challenge"]
                        private = serialization.load_pem_private_key(approved.json()["private_key"].encode("ascii"), password=None)
                        proof = {"challenge": text, "signature": base64.b64encode(private.sign(text.encode("ascii"))).decode("ascii")}
                        assert member.post("/v1/member/key-registration", json=proof).status_code == 200
                        assert member.post("/v1/member/key-registration", json=proof).status_code == 409
                    active = admin.patch(f"/v1/participants/{code}/status", json={"status": "ACTIVE", "reason": "Demo"})
                    assert active.status_code == 200

            # 3. Đăng nhập và chuyển tiền qua HTTP thật tới gateway thật.
            with httpx.Client(base_url=base_url, timeout=10, trust_env=False) as client:
                login = client.post("/api/login", json={"username": "0967231469", "password": "1"})
                assert login.status_code == 200, login.text
                client.headers["X-CSRF-Token"] = login.json()["csrf"]
                data = {
                    "request_id": str(uuid4()),
                    "account_id": 1,
                    "destination_bank": "BANK_B",
                    "destination_number": "0867226364",
                    "recipient_name": "NGUYEN DINH DAT",
                    "amount": 250000,
                    "memo": "Chuyển thử qua gateway thật",
                }
                data = confirm(client, data)
                sent = client.post("/api/transfers", json=data)
                assert sent.status_code == 200, sent.text
                result = sent.json()
                assert result["status"] == "RECEIVED", result
                assert result["receipt_id"]
                retry = client.post("/api/transfers", json=data).json()
                assert retry["id"] == result["id"]
                account = client.get("/api/accounts").json()[0]
                assert account["balance"] == 100000000 and account["held"] == 250000 and account["available"] == 99750000
                with central.connect() as database:
                    rows = database.execute(
                        sql("SELECT message_id, claimed_participant_id, verification_status, payload FROM ingress_receipts")
                    ).all()
                    assert len(rows) == 1, rows
                    assert rows[0][:3] == (result["message_id"], "BANK_A", "PENDING")
                    assert b"pacs.008.001.08" in rows[0][3]
                print("PASS: HTTP login -> bank demo -> gateway XML/XSD -> receipt DB -> RECEIVED/PENDING; retry giữ 1 receipt.", flush=True)

                # 4. Một bên bị treo: từ chối và giải phóng giữ chỗ, không tạo thêm receipt.
                with httpx.Client(base_url=participants_url, headers={"X-Admin-Key": admin_key}, trust_env=False, event_hooks=KEYED) as admin:
                    assert admin.patch("/v1/participants/BANK_B/status", json={"status": "SUSPENDED", "reason": "Demo"}).status_code == 200
                rejected = client.post("/api/transfers", json=confirm(client, {**data, "request_id": str(uuid4()), "amount": 100000})).json()
                assert rejected["status"] == "REJECTED", rejected
                assert client.get("/api/accounts").json()[0]["held"] == 250000
                with central.connect() as database:
                    assert database.execute(sql("SELECT COUNT(*) FROM ingress_receipts")).scalar() == 1
                print("PASS: receiver SUSPENDED -> 422 -> REJECTED, giải phóng giữ chỗ, không thêm receipt.", flush=True)

                # 5. Participants ngừng phục vụ: gateway trả 503, demo giữ tiền và không thêm receipt.
                processes[2].terminate()
                processes[2].wait(timeout=10)
                unavailable = client.post("/api/transfers", json=confirm(client, {**data, "request_id": str(uuid4()), "amount": 100000})).json()
                assert unavailable["status"] == "UNKNOWN", unavailable
                assert client.get("/api/accounts").json()[0]["held"] == 350000
                with central.connect() as database:
                    assert database.execute(sql("SELECT COUNT(*) FROM ingress_receipts")).scalar() == 1
                print("PASS: participants mất kết nối -> 503 -> UNKNOWN, giữ chỗ, không thêm receipt.", flush=True)

                # 6. Gateway ngừng phục vụ: giữ tiền, ghi UNKNOWN, không báo chuyển thành công.
                processes[0].terminate()
                processes[0].wait(timeout=10)
                failed = client.post("/api/transfers", json=confirm(client, {**data, "request_id": str(uuid4()), "amount": 100000})).json()
                assert failed["status"] == "UNKNOWN", failed
                assert client.get("/api/accounts").json()[0]["held"] == 450000
                print("PASS: gateway mất kết nối -> UNKNOWN, giữ chỗ, không ghi có.", flush=True)
            if serve:
                print(f"UI_URL={base_url}", flush=True)
                print(f"DEMO_DATABASE={directory / 'bank.db'}", flush=True)
                print("Giữ demo để kiểm tra UI; gateway đã dừng cho case mất kết nối. Ctrl+C để dọn tiến trình và kho tạm.", flush=True)
                while True:
                    time.sleep(1)
        finally:
            for process in processes:
                if process.poll() is None:
                    process.terminate()
                process.wait(timeout=10)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--serve", action="store_true")
    arguments = parser.parse_args()
    try:
        run(serve=arguments.serve)
    except KeyboardInterrupt:
        pass
