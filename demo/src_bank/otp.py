import hashlib
import json
import secrets
import time
from uuid import uuid4

import banking
from fastapi import HTTPException
from store import connect

OTP_TTL_SECONDS = 180
OTP_MAX_ATTEMPTS = 5
FINGERPRINT_FIELDS = ["request_id", "account_id", "destination_bank", "destination_number", "recipient_name", "amount", "memo"]
EXPIRED = "Mã OTP đã hết hiệu lực. Vui lòng lấy mã mới."


def fingerprint(data: dict) -> str:
    canonical = json.dumps({field: data[field] for field in FINGERPRINT_FIELDS}, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


def code_hash(salt: str, code: str) -> str:
    return hashlib.sha256(bytes.fromhex(salt) + code.encode()).hexdigest()


def issue(user: dict, data: dict) -> dict:
    # 1. Kiểm tra lệnh như khi tạo thật (tài khoản của chính mình, ngân hàng nhận, số dư khả dụng) trước khi phát mã.
    with connect(write=True) as connection:
        banking.check_transfer(connection, user, data)

        # 2. Mã mới thay mọi mã chưa dùng của người dùng; chỉ lưu hash có salt, mã gắn với đúng nội dung lệnh.
        connection.execute("DELETE FROM otp_challenges WHERE user_id=%s AND (consumed_at IS NULL OR expires_at<%s)", (user["id"], int(time.time())))
        code = f"{secrets.randbelow(1_000_000):06d}"
        salt = secrets.token_hex(16)
        challenge_id = str(uuid4())
        expires_at = int(time.time()) + OTP_TTL_SECONDS
        connection.execute(
            "INSERT INTO otp_challenges (id, user_id, fingerprint, salt, code_hash, expires_at) VALUES (%s, %s, %s, %s, %s, %s)",
            (challenge_id, user["id"], fingerprint(data), salt, code_hash(salt, code), expires_at),
        )
    # 3. Demo chưa có kênh SMS/Smart OTP: trả mã để giao diện mô phỏng tin nhắn đến điện thoại khách hàng.
    return {"challenge_id": challenge_id, "expires_in": OTP_TTL_SECONDS, "demo_code": code}


def verify_and_consume(user: dict, challenge_id: str, code: str, data: dict) -> None:
    # 1. Đọc thử thách của chính người dùng trong transaction khóa ghi để hai lần gửi đồng thời không cùng dùng một mã.
    with connect(write=True) as connection:
        row = connection.execute("SELECT * FROM otp_challenges WHERE id=%s AND user_id=%s", (challenge_id, user["id"])).fetchone()
        if (
            row is None
            or row["consumed_at"] is not None
            or row["expires_at"] < int(time.time())
            or row["attempts"] >= OTP_MAX_ATTEMPTS
            or not secrets.compare_digest(row["fingerprint"], fingerprint(data))
        ):
            raise HTTPException(410, EXPIRED)

        # 2. Sai mã thì ghi nhận số lần thử (commit) rồi mới báo lỗi; đúng mã thì đánh dấu đã dùng.
        if not secrets.compare_digest(row["code_hash"], code_hash(row["salt"], code)):
            attempts = row["attempts"] + 1
            connection.execute("UPDATE otp_challenges SET attempts=%s WHERE id=%s", (attempts, challenge_id))
            left = OTP_MAX_ATTEMPTS - attempts
        else:
            connection.execute("UPDATE otp_challenges SET consumed_at=%s WHERE id=%s", (int(time.time()), challenge_id))
            return
    if left <= 0:
        raise HTTPException(410, "Nhập sai mã OTP quá số lần cho phép. Vui lòng lấy mã mới.")
    raise HTTPException(422, f"Mã OTP không đúng. Bạn còn {left} lần thử.")
