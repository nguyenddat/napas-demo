import base64
import json
from datetime import UTC, datetime
from hashlib import sha256
from typing import Literal
from uuid import UUID, uuid4
from xml.etree.ElementTree import Element, SubElement, tostring

import httpx
from config import BANK_CODE_PATTERN, get_settings
from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from pydantic import BaseModel, ConfigDict, Field

NAMESPACE = "urn:iso:std:iso:20022:tech:xsd:pacs.008.001.08"


def build_message(transfer: dict) -> bytes:
    root = Element("Document", xmlns=NAMESPACE)

    def add(parent: Element, name: str, value: str | None = None, **attributes: str) -> Element:
        node = SubElement(parent, name, attributes)
        node.text = value
        return node

    message = add(root, "FIToFICstmrCdtTrf")
    header = add(message, "GrpHdr")
    add(header, "MsgId", transfer["message_id"])
    add(header, "CreDtTm", transfer["created_at"])
    add(header, "NbOfTxs", "1")
    settlement = add(header, "SttlmInf")
    add(settlement, "SttlmMtd", "CLRG")
    add(add(settlement, "ClrSys"), "Prtry", "BANK_DEMO")
    transaction = add(message, "CdtTrfTxInf")
    payment = add(transaction, "PmtId")
    add(payment, "EndToEndId", transfer["message_id"])
    # UETR (UUIDv4) cố định theo lệnh, là khóa chống trùng nghiệp vụ toàn hệ thống tại NAPAS.
    add(payment, "UETR", transfer["uetr"])
    add(transaction, "IntrBkSttlmAmt", str(transfer["amount"]), Ccy="VND")
    add(transaction, "ChrgBr", "SHAR")
    add(add(transaction, "Dbtr"), "Nm", transfer["sender_name"])
    add(add(add(add(transaction, "DbtrAcct"), "Id"), "Othr"), "Id", transfer["source_number"])
    add(add(add(add(transaction, "DbtrAgt"), "FinInstnId"), "Othr"), "Id", transfer["source_bank"])
    add(add(add(add(transaction, "CdtrAgt"), "FinInstnId"), "Othr"), "Id", transfer["destination_bank"])
    add(add(transaction, "Cdtr"), "Nm", transfer["recipient_name"])
    add(add(add(add(transaction, "CdtrAcct"), "Id"), "Othr"), "Id", transfer["destination_number"])
    if transfer["memo"]:
        add(add(transaction, "RmtInf"), "Ustrd", transfer["memo"])
    return tostring(root, encoding="utf-8", xml_declaration=True)


def signed_headers(path: str, payload: bytes, content_type: str, idempotency_key: str | None = None) -> dict:
    # Ký envelope LOCAL_ED25519_V2 bằng PEM phía server của chính ngân hàng; đọc khóa mỗi lần, lỗi signer không gửi unsigned.
    # Mỗi lần gửi (kể cả gửi lại) dùng nonce mới; Idempotency-Key nằm trong nội dung ký, rỗng với API chỉ đọc.
    settings = get_settings()
    headers = {
        "Content-Type": content_type,
        "X-Participant-ID": settings.bank_code,
        "X-Nonce": uuid4().hex,
        "X-Timestamp": str(int(datetime.now(UTC).timestamp() * 1000)),
    }
    if idempotency_key is not None:
        headers["Idempotency-Key"] = idempotency_key
    if settings.signing_key_file is None:
        return headers
    with settings.signing_key_file.open("rb") as stream:
        pem = stream.read(4097)
    if len(pem) > 4096:
        raise ValueError
    key = serialization.load_pem_private_key(pem, password=None)
    if not isinstance(key, Ed25519PrivateKey):
        raise ValueError
    envelope = "\n".join(
        [
            "NAPAS-LOCAL-ED25519-V2",
            "POST",
            path,
            headers["X-Participant-ID"],
            headers["X-Timestamp"],
            headers["X-Nonce"],
            idempotency_key or "",
            sha256(payload).hexdigest(),
        ]
    ).encode("ascii")
    headers["X-Signature"] = base64.b64encode(key.sign(envelope)).decode("ascii")
    return headers


def submit(transfer: dict) -> tuple[str, str | None, str]:
    settings = get_settings()
    payload = build_message(transfer)
    # 1. Signer local đọc PEM phía server mỗi lần; cấu hình signer lỗi thì giữ UNKNOWN, không gửi unsigned.
    try:
        headers = signed_headers("/v1/gateway/message", payload, "application/xml", transfer["idempotency_key"])
    except (OSError, ValueError, TypeError, UnsupportedAlgorithm):
        return "UNKNOWN", None, "Signer local chưa sẵn sàng; giữ tiền để đối soát."
    # 2. Gửi bytes đã ký; không suy timeout thành thất bại tài chính. Gửi lại chỉ qua bộ đối soát với cùng Idempotency-Key.
    try:
        with httpx.Client(timeout=settings.gateway_timeout, follow_redirects=False, trust_env=False) as client:
            response = client.post(settings.gateway_url.rstrip("/") + "/v1/gateway/message", content=payload, headers=headers)
        code = error_code(response)
        # 2.1. Từ chối định dạng/profile/thành viên là cuối cùng; khóa idempotency bị dùng sai là lỗi phía mình, giữ tiền để đối soát.
        if response.status_code in {413, 415} or (response.status_code == 422 and code != "IDEMPOTENCY_KEY_REUSED"):
            return "REJECTED", None, "Gateway từ chối định dạng thông điệp; đã giải phóng tiền giữ chỗ."
        # 2.2. MsgId đã được NAPAS tiếp nhận (lớp chống trùng nghiệp vụ): dùng receipt cũ của chính ngân hàng này.
        if response.status_code == 409 and code == "INGRESS_DUPLICATE_MESSAGE":
            receipt = str(UUID(response.json()["detail"]["receipt_id"]))
            return "RECEIVED", receipt, "NAPAS đã tiếp nhận lệnh này trước đó, chờ xử lý; chưa trừ sổ."
        if response.status_code == 201:
            result = response.json()
            if not isinstance(result["receipt_id"], str):
                raise ValueError
            receipt = str(UUID(result["receipt_id"]))
            if (
                result["status"] == "RECEIVED"
                and result["verification_status"] == "PENDING"
                and result["message_type"] == "pacs.008.001.08"
                and result["message_id"] == transfer["message_id"]
            ):
                return "RECEIVED", receipt, "NAPAS đã tiếp nhận, chờ xử lý; chưa trừ sổ, người nhận chưa được ghi có."
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        pass
    return "UNKNOWN", None, "Chưa rõ kết quả gửi; giữ tiền, bộ đối soát gửi lại cùng Idempotency-Key."


def error_code(response: httpx.Response) -> str | None:
    try:
        detail = response.json().get("detail")
    except ValueError:
        return None
    return detail.get("code") if isinstance(detail, dict) else None


def query_status(receipt_id: str) -> dict | None:
    settings = get_settings()
    payload = json.dumps({"receipt_id": receipt_id}, separators=(",", ":")).encode("ascii")
    # 1. Tra cứu trạng thái bằng chữ ký của chính ngân hàng gửi; gateway chỉ trả receipt thuộc ngân hàng này.
    try:
        headers = signed_headers("/v1/gateway/status", payload, "application/json")
        if "X-Signature" not in headers:
            return None
        with httpx.Client(timeout=settings.gateway_timeout, follow_redirects=False, trust_env=False) as client:
            response = client.post(settings.gateway_url.rstrip("/") + "/v1/gateway/status", content=payload, headers=headers)
        if response.status_code != 200:
            return None
        result = response.json()
        # 2. Chỉ nhận kết quả khớp receipt; thiếu payment hoặc trạng thái chưa cuối thì giữ nguyên để lần sau tra cứu lại.
        if result.get("receipt_id") != receipt_id:
            return None
        return result
    except (OSError, ValueError, TypeError, UnsupportedAlgorithm, httpx.HTTPError):
        return None


class Receiver(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: str = Field(pattern=BANK_CODE_PATTERN)
    name: str = Field(min_length=1, max_length=255, pattern=r"\S")
    status: Literal["ACTIVE"]


class Directory(BaseModel):
    model_config = ConfigDict(extra="forbid")
    participant_id: str
    version: str = Field(pattern=r"^[0-9a-f]{64}$")
    participants: list[Receiver]


def fetch_directory() -> dict[str, str]:
    # 1. Chỉ dùng khóa ký của chính ngân hàng để lấy danh bạ đầy đủ.
    settings = get_settings()
    path = "/v1/gateway/participants"
    headers = signed_headers(path, b"{}", "application/json")
    if "X-Signature" not in headers:
        raise ValueError("Chưa có khóa ký danh bạ.")
    with httpx.Client(timeout=settings.gateway_timeout, follow_redirects=False, trust_env=False) as client:
        response = client.post(settings.gateway_url.rstrip("/") + path, content=b"{}", headers=headers)
    response.raise_for_status()
    # 2. Từ chối toàn bộ bản cập nhật nếu sai bên gọi, lặp mã hoặc chứa chính mình.
    result = Directory.model_validate_json(response.content)
    banks = {bank.code: bank.name for bank in result.participants}
    if result.participant_id != settings.bank_code or settings.bank_code in banks or len(banks) != len(result.participants):
        raise ValueError("Danh bạ không hợp lệ.")
    return banks


def account_inquiry(destination_bank: str, account_number: str) -> dict | None:
    settings = get_settings()
    payload = json.dumps({"destination_bank": destination_bank, "account_number": account_number}, separators=(",", ":")).encode("ascii")
    # 1. Tra cứu tên người nhận qua NAPAS bằng chữ ký của chính ngân hàng; gateway lấy ngân hàng gửi từ chữ ký.
    try:
        headers = signed_headers("/v1/gateway/account-inquiry", payload, "application/json")
        if "X-Signature" not in headers:
            return None
        with httpx.Client(timeout=settings.gateway_timeout, follow_redirects=False, trust_env=False) as client:
            response = client.post(settings.gateway_url.rstrip("/") + "/v1/gateway/account-inquiry", content=payload, headers=headers)
        # 2. Ngân hàng nhận chưa kết nối hoặc chưa hoạt động là từ chối rõ ràng; lỗi khác coi như chưa tra cứu được.
        if response.status_code in {404, 409}:
            return {"status": "REFUSED"}
        if response.status_code != 200:
            return None
        result = response.json()
        if (
            result.get("participant_id") != settings.bank_code
            or result.get("destination_bank") != destination_bank
            or result.get("account_number") != account_number
            or result.get("status") not in {"FOUND", "NOT_FOUND"}
            or (result["status"] == "FOUND") != isinstance(result.get("account_name"), str)
        ):
            return None
        return result
    except (OSError, ValueError, TypeError, UnsupportedAlgorithm, httpx.HTTPError):
        return None


def clearing_report(batch_id: str | None) -> dict | None:
    settings = get_settings()
    payload = json.dumps({"batch_id": batch_id} if batch_id else {}, separators=(",", ":")).encode("ascii")
    # Báo cáo bù trừ của chính ngân hàng, ký LOCAL_ED25519_V2 trên path riêng; gateway lấy danh tính từ chữ ký.
    try:
        headers = signed_headers("/v1/gateway/clearing-report", payload, "application/json")
        if "X-Signature" not in headers:
            return None
        with httpx.Client(timeout=settings.gateway_timeout, follow_redirects=False, trust_env=False) as client:
            response = client.post(settings.gateway_url.rstrip("/") + "/v1/gateway/clearing-report", content=payload, headers=headers)
        if response.status_code == 404:
            return {"not_found": True}
        if response.status_code != 200:
            return None
        result = response.json()
        if result.get("participant_id") != settings.bank_code:
            return None
        return result
    except (OSError, ValueError, TypeError, UnsupportedAlgorithm, httpx.HTTPError):
        return None
