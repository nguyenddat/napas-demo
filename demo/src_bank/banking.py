from datetime import UTC, datetime
from uuid import uuid4

import gateway
from config import get_settings
from fastapi import HTTPException
from store import connect, receiver_directory

HELD = "'SUBMITTING','RECEIVED','UNKNOWN'"
UNFINALIZED = "NOT EXISTS (SELECT 1 FROM transfer_outcomes o WHERE o.transfer_id=t.id)"
TRANSFER_QUERY = (
    "SELECT t.*, a.number source_number, u.name sender_name, o.status payment_status, o.reason payment_reason, o.payment_id "
    "FROM transfers t JOIN accounts a ON a.id=t.account_id JOIN users u ON u.id=t.user_id "
    "LEFT JOIN transfer_outcomes o ON o.transfer_id=t.id "
)


def transfer_view(row) -> dict:
    return {**dict(row), "source_bank": get_settings().bank_code}


def held_amount(connection, account_id: int, exclude: str | None = None) -> int:
    return connection.execute(
        f"SELECT COALESCE(SUM(t.amount),0)::bigint AS held "
        f"FROM transfers t WHERE t.account_id=%s AND t.status IN ({HELD}) AND {UNFINALIZED} AND t.id<>%s",
        (account_id, exclude or ""),
    ).fetchone()["held"]


def accounts(user_id: int) -> list[dict]:
    bank_code = get_settings().bank_code
    with connect() as connection:
        rows = connection.execute("SELECT * FROM accounts WHERE user_id=%s ORDER BY id", (user_id,)).fetchall()
        result = []
        for row in rows:
            held = held_amount(connection, row["id"])
            result.append({**dict(row), "bank": bank_code, "held": held, "available": row["balance"] - held})
        return result


def transfers(user_id: int) -> list[dict]:
    with connect() as connection:
        rows = connection.execute(TRANSFER_QUERY + "WHERE t.user_id=%s ORDER BY t.created_at DESC LIMIT 100", (user_id,))
        return [transfer_view(row) for row in rows]


def incoming(user_id: int) -> list[dict]:
    with connect() as connection:
        rows = connection.execute(
            "SELECT c.payment_id, c.source_bank, c.source_number, c.debtor_name, c.destination_number, c.amount, c.memo, c.status, "
            "c.reason, c.created_at FROM incoming_credits c JOIN accounts a ON a.id=c.account_id WHERE a.user_id=%s "
            "ORDER BY c.created_at DESC LIMIT 100",
            (user_id,),
        )
        return [dict(row) for row in rows]


def check_transfer(connection, user: dict, data: dict):
    settings = get_settings()
    source = connection.execute("SELECT * FROM accounts WHERE id=%s AND user_id=%s", (data["account_id"], user["id"])).fetchone()
    if source is None:
        raise HTTPException(404, "Không tìm thấy tài khoản của bạn.")
    # Ngân hàng gửi không biết sổ của ngân hàng nhận; tài khoản nhận được ngân hàng nhận kiểm tra khi NAPAS chuyển lệnh.
    if data["destination_bank"] == settings.bank_code or data["destination_bank"] not in receiver_directory(connection):
        raise HTTPException(422, "Ngân hàng nhận không nằm trong danh sách liên ngân hàng của demo.")
    if data["amount"] > source["balance"] - held_amount(connection, source["id"]):
        raise HTTPException(409, "Số dư khả dụng không đủ.")
    return source


def has_request(user: dict, request_id: str) -> bool:
    with connect() as connection:
        return connection.execute("SELECT 1 FROM transfers WHERE user_id=%s AND request_id=%s", (user["id"], request_id)).fetchone() is not None


def create_transfer(user: dict, data: dict) -> dict:
    # 1. Khóa dòng bank_meta để kiểm tra quyền, chống gửi lặp và giữ tiền nguyên tử.
    with connect(write=True) as connection:
        existing = connection.execute(TRANSFER_QUERY + "WHERE t.user_id=%s AND t.request_id=%s", (user["id"], data["request_id"])).fetchone()
        if existing:
            for field in ["account_id", "destination_bank", "destination_number", "recipient_name", "amount", "memo"]:
                if existing[field] != data[field]:
                    raise HTTPException(409, "Mã yêu cầu đã được dùng với nội dung khác.")
            return transfer_view(existing)
        source = check_transfer(connection, user, data)

        # 2. Ghi lệnh SUBMITTING và giữ chỗ trước khi gọi gateway; chưa trừ sổ.
        identifier = uuid4().hex
        connection.execute(
            "INSERT INTO transfers (id, request_id, user_id, account_id, destination_bank, destination_number, recipient_name, amount, memo, "
            "status, message_id, created_at, detail, uetr, idempotency_key) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, 'SUBMITTING', %s, %s, %s, %s, %s)",
            (
                identifier,
                data["request_id"],
                user["id"],
                source["id"],
                data["destination_bank"],
                data["destination_number"],
                data["recipient_name"],
                data["amount"],
                data["memo"],
                "D" + identifier,
                datetime.now(UTC).isoformat(),
                "Đang gửi đến NAPAS; tiền được giữ chỗ.",
                # UETR và Idempotency-Key cố định theo lệnh: gửi lại (kể cả từ bộ đối soát) dùng đúng bytes và khóa này.
                str(uuid4()),
                str(uuid4()),
            ),
        )
        transfer = transfer_view(connection.execute(TRANSFER_QUERY + "WHERE t.id=%s", (identifier,)).fetchone())

    # 3. Gửi HTTP phía server ngoài transaction DB; chưa rõ kết quả thì bộ đối soát gửi lại cùng Idempotency-Key, không gửi lệnh mới.
    status, receipt_id, detail = gateway.submit(transfer)

    # 4. Lưu đúng kết quả tiếp nhận. Lỗi/crash để lại SUBMITTING vẫn giữ tiền an toàn.
    return record_submission(identifier, status, receipt_id, detail)


def record_submission(identifier: str, status: str, receipt_id: str | None, detail: str) -> dict:
    # Chỉ cập nhật lệnh chưa có receipt; UNKNOWN giữ nguyên tiền giữ chỗ để lần gửi lại cùng khóa quyết định.
    with connect(write=True) as connection:
        connection.execute(
            "UPDATE transfers SET status=%s, receipt_id=%s, detail=%s WHERE id=%s AND status IN ('SUBMITTING','UNKNOWN') AND receipt_id IS NULL",
            (status, receipt_id, detail, identifier),
        )
        return transfer_view(connection.execute(TRANSFER_QUERY + "WHERE t.id=%s", (identifier,)).fetchone())


def finalize(transfer_id: str, payment_id: str, status: str, reason: str) -> bool:
    # 1. Chốt một lần trong transaction khóa ghi; ACCEPTED trừ sổ đúng số đã giữ chỗ, REJECTED chỉ giải phóng.
    with connect(write=True) as connection:
        transfer = connection.execute(
            f"SELECT t.* FROM transfers t WHERE t.id=%s AND t.status='RECEIVED' AND {UNFINALIZED}", (transfer_id,)
        ).fetchone()
        if transfer is None:
            return False
        if status == "ACCEPTED":
            connection.execute("UPDATE accounts SET balance=balance-%s WHERE id=%s", (transfer["amount"], transfer["account_id"]))
        detail = "NAPAS xác nhận ngân hàng nhận đã ghi có; đã trừ sổ." if status == "ACCEPTED" else "NAPAS từ chối lệnh; đã giải phóng giữ chỗ."
        connection.execute(
            "INSERT INTO transfer_outcomes VALUES (%s, %s, %s, %s, %s)", (transfer_id, payment_id, status, reason, datetime.now(UTC).isoformat())
        )
        connection.execute("UPDATE transfers SET detail=%s WHERE id=%s", (detail, transfer_id))
        return True
