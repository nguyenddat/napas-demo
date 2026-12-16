import logging
import signal
import sys
import threading
from datetime import UTC, datetime, timedelta

import banking
import gateway
from config import get_settings
from store import connect

FINAL = {"ACCEPTED", "REJECTED"}


def resubmit_once(limit: int = 20, grace_seconds: int = 10) -> int:
    # 1. Lệnh SUBMITTING/UNKNOWN chưa có receipt quá thời gian chờ: gửi lại đúng bytes với cùng Idempotency-Key và nonce mới.
    # NAPAS phát lại receipt nếu lần trước đã commit, hoặc tiếp nhận lần đầu; không thể tạo lệnh thứ hai. Lệnh cũ không có khóa vẫn đối soát tay.
    cutoff = (datetime.now(UTC) - timedelta(seconds=grace_seconds)).isoformat()
    with connect() as connection:
        stuck = connection.execute(
            banking.TRANSFER_QUERY + "WHERE t.status IN ('SUBMITTING','UNKNOWN') AND t.receipt_id IS NULL AND t.idempotency_key IS NOT NULL "
            f"AND t.created_at < %s AND {banking.UNFINALIZED} ORDER BY t.created_at LIMIT %s",
            (cutoff, limit),
        ).fetchall()
    resolved = 0
    for row in stuck:
        transfer = banking.transfer_view(row)
        status, receipt_id, detail = gateway.submit(transfer)
        banking.record_submission(transfer["id"], status, receipt_id, detail)
        resolved += status != "UNKNOWN"
    return resolved


def reconcile_once(limit: int = 20) -> int:
    # 2. Lấy lệnh đã được NAPAS tiếp nhận nhưng chưa có kết quả cuối.
    with connect() as connection:
        pending = connection.execute(
            f"SELECT t.id, t.receipt_id FROM transfers t WHERE t.status='RECEIVED' AND t.receipt_id IS NOT NULL AND {banking.UNFINALIZED} "
            "ORDER BY t.created_at LIMIT %s",
            (limit,),
        ).fetchall()
    finalized = 0
    for transfer in pending:
        # 3. Tra cứu status ký qua gateway; chỉ trạng thái cuối mới chốt ghi nợ hoặc giải phóng giữ chỗ.
        status = gateway.query_status(transfer["receipt_id"])
        if not status or status.get("processing_state") not in FINAL or not isinstance(status.get("payment_id"), str):
            continue
        reason = "NAPAS_" + status["processing_state"]
        if banking.finalize(transfer["id"], status["payment_id"], status["processing_state"], reason):
            finalized += 1
    return finalized


def main() -> None:
    settings = get_settings()
    if settings.signing_key_file is None:
        raise SystemExit("Bộ đối soát cần BANK_DEMO_SIGNING_KEY_FILE để ký tra cứu trạng thái.")
    stop = threading.Event()
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    while not stop.is_set():
        try:
            resubmitted = resubmit_once()
            if resubmitted:
                logging.warning("Đã có kết quả tiếp nhận cho %s lệnh gửi lại cùng Idempotency-Key.", resubmitted)
            count = reconcile_once()
            if count:
                logging.warning("Đã chốt %s lệnh theo kết quả NAPAS.", count)
        except Exception:
            logging.warning("Vòng đối soát chưa hoàn tất; lệnh vẫn giữ tiền và sẽ thử lại.")
        stop.wait(settings.reconcile_interval)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(message)s")
    main()
