import json
import sys
import time
from http.cookiejar import CookieJar
from urllib.request import HTTPCookieProcessor, Request, build_opener
from uuid import uuid4

base = "http://127.0.0.1:38100"
origin = sys.argv[1]


def login(bank, username):
    opener = build_opener(HTTPCookieProcessor(CookieJar()))
    headers = {"Origin": origin, "Content-Type": "application/json"}

    def api(path, data=None):
        body = json.dumps(data).encode() if data is not None else None
        with opener.open(Request(f"{base}/bank-{bank}/api/{path}", data=body, headers=headers), timeout=20) as response:
            return json.load(response)

    headers["X-CSRF-Token"] = api("login", {"username": username, "password": "1"})["csrf"]
    return api


a = login("a", "0967231469")
b = login("b", "0867226364")
source = a("accounts")[0]
target = b("accounts")[0]
amount = 150_000
draft = {
    "request_id": str(uuid4()),
    "account_id": source["id"],
    "destination_bank": "BANK_B",
    "destination_number": target["number"],
    "recipient_name": "NGUYEN DINH DAT",
    "amount": amount,
    "memo": "Demo EC2 A-B",
}
issued = a("transfers/otp", draft)
transfer = a("transfers", {**draft, "challenge_id": issued["challenge_id"], "otp": issued["demo_code"]})
print(f"Đã gửi lệnh {transfer['id']} tới gateway.", flush=True)

for _ in range(45):
    row = next(row for row in a("transfers") if row["id"] == transfer["id"])
    if row["payment_status"] == "REJECTED":
        raise SystemExit(f"Lệnh bị từ chối: {row['detail']}")
    if row["payment_status"] == "ACCEPTED":
        incoming = [row_b for row_b in b("incoming") if row_b["payment_id"] == row["payment_id"]]
        if incoming:
            assert len(incoming) == 1 and incoming[0]["amount"] == amount
            final_a, final_b = a("accounts")[0], b("accounts")[0]
            assert final_a["balance"] == source["balance"] - amount and final_a["held"] == 0
            assert final_b["balance"] == target["balance"] + amount
            print(json.dumps({
                "status": "ACCEPTED", "payment_id": row["payment_id"], "receipt_id": row["receipt_id"],
                "amount": amount, "before_a": source["balance"], "after_a": final_a["balance"],
                "before_b": target["balance"], "after_b": final_b["balance"],
            }))
            break
    time.sleep(2)
else:
    raise SystemExit("Hết thời gian chờ kết quả chuyển tiền. Kiểm tra lệnh đã gửi trước khi chạy lại.")
