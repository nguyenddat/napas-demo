"""Chạy từ máy local. Tạo một giao dịch demo và thử lại đồng thời qua gateway."""
import argparse
import base64
import json
import secrets
import subprocess
import sys
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

import httpx
from cryptography.hazmat.primitives.serialization import load_pem_private_key

sys.stdout.reconfigure(encoding="utf-8")

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--ssh-key", type=Path, required=True)
parser.add_argument("--bank-key", type=Path, required=True)
parser.add_argument("--duration", type=int, default=180)
parser.add_argument("--concurrency", type=int, default=24)
parser.add_argument("--burst", type=int, default=24, help="Số lệnh chuyển tiền mới gửi đồng thời sau lượt thử lại")
parser.add_argument("--output", type=Path, default=Path("load-results"))
args = parser.parse_args()
if not 30 <= args.duration <= 300 or not 2 <= args.concurrency <= 32 or not 0 <= args.burst <= 48:
    parser.error("duration từ 30 đến 300 giây, concurrency từ 2 đến 32")
args.output.mkdir(parents=True, exist_ok=True)
run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def ssh(host, command, code=None):
    result = subprocess.run(["ssh", "-i", str(args.ssh_key), "-o", "ConnectTimeout=8",
        f"ubuntu@{host}", command], input=code, text=True, encoding="utf-8", capture_output=True, timeout=60)
    if result.returncode:
        raise RuntimeError(result.stderr[-1500:])
    return result.stdout


def bank_login(bank, username):
    client = httpx.Client(base_url=f"http://54.206.49.229:38100/bank-{bank}/api/",
        headers={"Origin": "http://54.206.49.229:38100"}, timeout=30, trust_env=False)
    response = client.post("login", json={"username": username, "password": "1"})
    response.raise_for_status()
    client.headers["X-CSRF-Token"] = response.json()["csrf"]
    return client


stop = threading.Event()
snapshots, monitor_errors = [], []


def monitor():
    with (args.output / f"{run_id}-hpa.jsonl").open("w", encoding="utf-8") as stream:
        while not stop.is_set():
            try:
                data = json.loads(ssh("3.104.106.62", "sudo k3s kubectl -n napas get hpa,pods -o json"))
                snapshot = {"time": datetime.now(timezone.utc).isoformat(), "items": data["items"]}
                snapshots.append(snapshot)
                stream.write(json.dumps(snapshot) + "\n")
                stream.flush()
            except Exception as error:
                monitor_errors.append(str(error))
            stop.wait(5)


with closing(bank_login("a", "0967231469")) as a, closing(bank_login("b", "0867226364")) as b:
    source = a.get("accounts").json()[0]
    target = b.get("accounts").json()[0]
    draft = {"request_id": str(uuid4()), "account_id": source["id"], "destination_bank": "BANK_B",
        "destination_number": target["number"], "recipient_name": "NGUYEN DINH DAT", "amount": 1000,
        "memo": "Local concurrent transfer " + run_id}
    issued = a.post("transfers/otp", json=draft)
    issued.raise_for_status()
    submitted = a.post("transfers", json={**draft, "challenge_id": issued.json()["challenge_id"], "otp": issued.json()["demo_code"]})
    submitted.raise_for_status()
    transfer_id = submitted.json()["id"]
    (args.output / f"{run_id}-transfer.json").write_text(json.dumps({
        "transfer_id": transfer_id, "draft": draft, "before_a": source["balance"], "before_b": target["balance"]
    }, indent=2), encoding="utf-8")
    # Chỉ đọc bản tin và mã chống trùng của giao dịch thực vừa được ngân hàng gửi.
    code = f'''
import base64,json
from store import connect
from gateway import build_message
with connect() as connection:
    row=dict(connection.execute("SELECT * FROM transfers WHERE id=%s", ({transfer_id!r},)).fetchone())
row.update(source_bank="BANK_A",source_number="0967231469",sender_name="NGUYEN DINH DAT")
print(json.dumps({{"payload":base64.b64encode(build_message(row)).decode(),"key":row["idempotency_key"],"message_id":row["message_id"]}}))
'''
    metadata = json.loads(ssh("54.206.49.229", "cd ~/napas-demo && sudo docker compose exec -T bank-a python -", code))
    payload = base64.b64decode(metadata["payload"])
    signer = load_pem_private_key(args.bank_key.read_bytes(), password=None)
    results, receipts, latencies = Counter(), set(), []
    guard = threading.Lock()
    observer = threading.Thread(target=monitor, daemon=True)
    observer.start()
    deadline = time.monotonic() + args.duration
    print(f"Đã tạo giao dịch {transfer_id}, 1.000 VND. Thử lại qua NAPAS trong {args.duration}s.", flush=True)

    def worker():
        with httpx.Client(timeout=25, trust_env=False, limits=httpx.Limits(max_keepalive_connections=0)) as client:
            while time.monotonic() < deadline:
                timestamp, nonce = str(int(time.time() * 1000)), uuid4().hex
                envelope = "\n".join(["NAPAS-LOCAL-ED25519-V2", "POST", "/v1/gateway/message", "BANK_A",
                    timestamp, nonce, metadata["key"], sha256(payload).hexdigest()]).encode("ascii")
                headers = {"Content-Type": "application/xml", "X-Participant-ID": "BANK_A", "X-Timestamp": timestamp,
                    "X-Nonce": nonce, "Idempotency-Key": metadata["key"], "X-Signature": base64.b64encode(signer.sign(envelope)).decode()}
                started = time.monotonic()
                try:
                    response = client.post("http://3.104.106.62:30800/v1/gateway/message", content=payload, headers=headers)
                    status = str(response.status_code)
                    receipt = response.json().get("receipt_id") if response.status_code == 201 else None
                except httpx.HTTPError as error:
                    status, receipt = type(error).__name__, None
                with guard:
                    results[status] += 1
                    latencies.append(time.monotonic() - started)
                    if receipt:
                        receipts.add(receipt)

    try:
        with ThreadPoolExecutor(max_workers=args.concurrency) as pool:
            futures = [pool.submit(worker) for _ in range(args.concurrency)]
            for future in futures:
                future.result()
    finally:
        stop.set()
        observer.join(timeout=65)

    customers = [{"username": f"LT{run_id}{index:02d}", "password": secrets.token_urlsafe(18)} for index in range(args.burst)]
    seed_code = "from store import add_customer\n"
    for customer in customers:
        seed_code += f"add_customer({customer['username']!r}, 'THU TAI EC2', {customer['username']!r}, 100000, {customer['password']!r})\n"
    ssh("54.206.49.229", "cd ~/napas-demo && sudo docker compose exec -T bank-a python -", seed_code)

    def send_new(index):
        customer = customers[index]
        with httpx.Client(base_url="http://54.206.49.229:38100/bank-a/api/",
                headers={"Origin": "http://54.206.49.229:38100"}, timeout=45, trust_env=False) as client:
            login = client.post("login", json=customer)
            login.raise_for_status()
            client.headers["X-CSRF-Token"] = login.json()["csrf"]
            account = client.get("accounts").json()[0]
            new_draft = {**draft, "request_id": str(uuid4()), "account_id": account["id"], "memo": f"Local burst {run_id} #{index}"}
            challenge = client.post("transfers/otp", json=new_draft)
            challenge.raise_for_status()
            response = client.post("transfers", json={**new_draft, "challenge_id": challenge.json()["challenge_id"], "otp": challenge.json()["demo_code"]})
            response.raise_for_status()
            identifier = response.json()["id"]
            for _ in range(60):
                row = next(row for row in client.get("transfers").json() if row["id"] == identifier)
                if row["payment_status"]:
                    break
                time.sleep(2)
            after = client.get("accounts").json()[0]
            return {**row, "balance_correct": after["balance"] == 99000 and after["held"] == 0}

    with ThreadPoolExecutor(max_workers=args.concurrency) as pool:
        burst_rows = list(pool.map(send_new, range(args.burst)))
    burst_ids = [row["id"] for row in burst_rows]
    all_ids = {transfer_id, *burst_ids}
    for _ in range(60):
        completed = [row for row in a.get("transfers").json() if row["id"] == transfer_id] + burst_rows
        if len(completed) == len(all_ids) and all(row["payment_status"] for row in completed):
            break
        time.sleep(2)
    final = next(row for row in completed if row["id"] == transfer_id)
    final_a, final_b = a.get("accounts").json()[0], b.get("accounts").json()[0]
    incoming = [row for row in b.get("incoming").json() if row["payment_id"] == final["payment_id"]]
    received_counts = Counter(row["payment_id"] for row in b.get("incoming").json())
    total_amount = (args.burst + 1) * 1000
    counts_code = f'''
import json
from sqlalchemy import text
from database.session import get_engine
with get_engine().connect() as connection:
    receipts=connection.scalar(text("select count(*) from ingress_receipts where message_id=:m and claimed_participant_id='BANK_A'"),{{"m":{metadata["message_id"]!r}}})
    payments=connection.scalar(text("select count(*) from switch_payments where receipt_id=:r"),{{"r":{final["receipt_id"]!r}}})
print(json.dumps({{"receipts":receipts,"payments":payments}}))
'''
    counts = json.loads(ssh("3.104.106.62", "sudo k3s kubectl -n napas exec -i deploy/gateway -- python -", counts_code))
    logs = ssh("3.104.106.62", "sudo k3s kubectl -n napas logs -l app=gateway --prefix --tail=10000")
    pod_requests = Counter(line.split("]", 1)[0] + "]" for line in logs.splitlines() if "/v1/gateway/message " in line)
    (args.output / f"{run_id}-gateway.log").write_text(logs, encoding="utf-8")
    peak = {}
    for snapshot in snapshots:
        for item in snapshot["items"]:
            if item["kind"] == "HorizontalPodAutoscaler":
                name = item["metadata"]["name"]
                peak[name] = max(peak.get(name, 0), item.get("status", {}).get("currentReplicas", 0))
    checks = {"accepted": final["payment_status"] == "ACCEPTED", "one_receipt": counts["receipts"] == 1,
        "one_payment": counts["payments"] == 1, "one_credit": len(incoming) == 1,
        "debit_once": final_a["balance"] == source["balance"] - 1000,
        "all_burst_debits_correct": all(row["balance_correct"] for row in burst_rows),
        "credit_once": final_b["balance"] == target["balance"] + total_amount,
        "all_distinct_transfers_accepted": len(all_ids) == args.burst + 1 and len(completed) == len(all_ids) and all(row["payment_status"] == "ACCEPTED" for row in completed),
        "all_distinct_transfers_received": all(received_counts[row["payment_id"]] == 1 for row in completed),
        "no_held_funds": final_a["held"] == source["held"],
        "all_retries_201": set(results) == {"201"} and len(receipts) == 1}
    report = {"run_id": run_id, "transfer_id": transfer_id, "payment_id": final["payment_id"],
        "concurrency": args.concurrency, "new_concurrent_transfers": args.burst, "total_amount": total_amount,
        "transfer_ids": sorted(all_ids), "statuses": dict(results), "peak_hpa_replicas": peak,
        "gateway_pod_request_counts": dict(pod_requests), "checks": checks, "monitor_errors": monitor_errors,
        "before_a": source["balance"], "after_a": final_a["balance"], "before_b": target["balance"], "after_b": final_b["balance"]}
    (args.output / f"{run_id}-result.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2), flush=True)
    if not all(checks.values()):
        raise SystemExit("Có kiểm tra chưa đạt. Xem report trước khi chạy lại vì giao dịch đã được tạo.")
