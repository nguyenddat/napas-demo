import json
import time
import unicodedata
from datetime import UTC, datetime
from hashlib import sha256
from secrets import compare_digest
from typing import Annotated, Literal
from uuid import UUID, uuid4

from config import BANK_CODE_PATTERN, get_settings
from fastapi import APIRouter, Depends, Header, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field, StrictInt
from store import connect

router = APIRouter(prefix="/internal/switch", tags=["napas-adapter"])
MAX_BALANCE = 9_000_000_000_000_000


def require_switch(x_switch_key: Annotated[str | None, Header(max_length=512)] = None) -> None:
    key = get_settings().switch_key
    if key is None:
        raise HTTPException(503, "Chưa cấu hình khóa kết nối NAPAS của ngân hàng.")
    if x_switch_key is None or not compare_digest(x_switch_key.encode(), key.get_secret_value().encode()):
        raise HTTPException(401, "Khóa kết nối NAPAS không hợp lệ.")


class Credit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    payment_id: UUID
    message_id: str = Field(min_length=1, max_length=35)
    source_bank: str = Field(pattern=BANK_CODE_PATTERN)
    source_number: str = Field(min_length=1, max_length=34)
    destination_bank: str = Field(pattern=BANK_CODE_PATTERN)
    destination_number: str = Field(min_length=1, max_length=34)
    amount: StrictInt = Field(gt=0, le=999_999_999_999)
    currency: Literal["VND"]
    memo: str = Field(max_length=140)
    debtor_name: str = Field(default="", max_length=140)


class AccountInquiry(BaseModel):
    model_config = ConfigDict(extra="forbid")
    inquiry_id: UUID
    source_bank: str = Field(pattern=BANK_CODE_PATTERN)
    destination_bank: str = Field(pattern=BANK_CODE_PATTERN)
    account_number: str = Field(min_length=1, max_length=34)


def display_name(name: str) -> str:
    # Tên hiển thị theo thông lệ chuyển khoản liên ngân hàng: in hoa, không dấu, một khoảng trắng.
    text = unicodedata.normalize("NFD", name.replace("đ", "d").replace("Đ", "D"))
    return " ".join("".join(char for char in text if unicodedata.category(char) != "Mn").upper().split())[:140]


def outcome(row) -> dict:
    return {key: row[key] for key in ["payment_id", "message_id", "status", "reference", "reason"]}


@router.get("/ready", dependencies=[Depends(require_switch)])
def ready() -> dict:
    with connect() as connection:
        connection.execute("SELECT payment_id FROM incoming_credits LIMIT 0")
        connection.execute("SELECT id FROM accounts LIMIT 0")
    return {"ready": True, "bank": get_settings().bank_code}


def idempotency_key(idempotency_key: Annotated[str | None, Header(max_length=80)] = None) -> str:
    # NAPAS gửi khóa cố định suy ra từ payment_id; nhận UUID chuẩn chữ thường (cho phép dạng sf-string có ngoặc kép).
    raw = (idempotency_key or "").strip().strip('"')
    if not raw:
        raise HTTPException(400, {"code": "IDEMPOTENCY_KEY_REQUIRED", "message": "Thiếu header Idempotency-Key."})
    try:
        valid = str(UUID(raw)) == raw
    except ValueError:
        valid = False
    if not valid:
        raise HTTPException(400, {"code": "IDEMPOTENCY_KEY_INVALID", "message": "Idempotency-Key phải là UUID dạng chuẩn chữ thường."})
    return raw


@router.post("/credits", dependencies=[Depends(require_switch)])
def credit(data: Credit, response: Response, key: Annotated[str, Depends(idempotency_key)]) -> dict:
    bank_code = get_settings().bank_code
    # 1. Chỉ nhận lệnh ghi có liên ngân hàng gửi tới đúng ngân hàng này.
    if data.destination_bank != bank_code or data.source_bank == bank_code:
        raise HTTPException(422, "Lệnh ghi có không thuộc ngân hàng nhận này.")
    fingerprint = sha256(json.dumps(data.model_dump(mode="json"), sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    with connect(write=True) as connection:
        # 2. Lớp HTTP: cùng Idempotency-Key và cùng nội dung phát lại kết quả đã ghi; khác nội dung trả 422.
        keyed = connection.execute("SELECT * FROM incoming_credits WHERE idempotency_key=%s", (key,)).fetchone()
        if keyed:
            if keyed["fingerprint"] != fingerprint:
                raise HTTPException(422, {"code": "IDEMPOTENCY_KEY_REUSED", "message": "Idempotency-Key đã dùng cho lệnh ghi có khác."})
            response.headers["Idempotent-Replayed"] = "true"
            return outcome(keyed)
        # 2.1. Lớp nghiệp vụ: cùng payment_id hoặc cùng ngân hàng gửi/MsgId trả lại kết quả cũ, khác nội dung trả 409.
        existing = connection.execute(
            "SELECT * FROM incoming_credits WHERE payment_id=%s OR (source_bank=%s AND message_id=%s)",
            (str(data.payment_id), data.source_bank, data.message_id),
        ).fetchall()
        if existing:
            if len(existing) != 1 or existing[0]["fingerprint"] != fingerprint:
                raise HTTPException(409, "Lệnh ghi có đã tồn tại với nội dung hoặc payment_id khác.")
            return outcome(existing[0])

        # 3. Kiểm tra tài khoản nhận trong sổ của chính ngân hàng rồi ghi có cùng transaction với bằng chứng.
        account = connection.execute("SELECT id, balance FROM accounts WHERE number=%s", (data.destination_number,)).fetchone()
        if account is None:
            status, reason = "REJECTED", "ACCOUNT_NOT_FOUND"
        elif account["balance"] + data.amount > MAX_BALANCE:
            status, reason = "REJECTED", "ACCOUNT_LIMIT_EXCEEDED"
        else:
            status, reason = "ACCEPTED", "CREDITED_LOCAL"
            connection.execute("UPDATE accounts SET balance=balance+%s WHERE id=%s", (data.amount, account["id"]))
        reference = "CR" + uuid4().hex
        connection.execute(
            "INSERT INTO incoming_credits (payment_id, reference, source_bank, message_id, fingerprint, account_id, source_number, debtor_name, "
            "destination_number, amount, memo, status, reason, created_at, idempotency_key) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (
                str(data.payment_id),
                reference,
                data.source_bank,
                data.message_id,
                fingerprint,
                account["id"] if account else None,
                data.source_number,
                data.debtor_name,
                data.destination_number,
                data.amount,
                data.memo,
                status,
                reason,
                datetime.now(UTC).isoformat(),
                key,
            ),
        )
        result = {"payment_id": str(data.payment_id), "message_id": data.message_id, "status": status, "reference": reference, "reason": reason}
    # 4. Giả lập mất phản hồi (opt-in, chỉ để kiểm thử): ghi có đã commit, phản hồi đến muộn hơn timeout của switching.
    delay = get_settings().fault_credit_response_delay
    if delay:
        time.sleep(delay)
    return result


@router.post("/accounts/inquiry", dependencies=[Depends(require_switch)])
def account_inquiry(data: AccountInquiry) -> dict:
    bank_code = get_settings().bank_code
    # 1. Chỉ trả lời tra cứu tài khoản của chính ngân hàng này, do ngân hàng khác hỏi qua NAPAS.
    if data.destination_bank != bank_code or data.source_bank == bank_code:
        raise HTTPException(422, "Yêu cầu tra cứu không thuộc ngân hàng nhận này.")
    # 2. Tra sổ của chính ngân hàng; chỉ trả tên hiển thị, không trả số dư hay thông tin khác của khách hàng.
    with connect() as connection:
        row = connection.execute("SELECT u.name FROM accounts a JOIN users u ON u.id=a.user_id WHERE a.number=%s", (data.account_number,)).fetchone()
    if row is None:
        return {"inquiry_id": str(data.inquiry_id), "status": "NOT_FOUND", "account_name": None}
    return {"inquiry_id": str(data.inquiry_id), "status": "FOUND", "account_name": display_name(row["name"])}
