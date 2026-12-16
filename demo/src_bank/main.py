import argparse
import asyncio
import getpass
import logging
import secrets
import sys
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated
from uuid import UUID

import banking
import gateway
import httpx
import otp
import psycopg
import uvicorn
from config import BANK_CODE_PATTERN, DIRECTORY, get_settings
from cryptography.exceptions import UnsupportedAlgorithm
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, StrictInt, StringConstraints
from security import hash_password, token_hash, verify_password
from store import StoreMismatchError, add_customer, connect, receiver_directory, save_directory, seed
from switching import router as switching_router


def sync_directory() -> bool:
    try:
        # 1. Lấy và kiểm tra danh bạ trước khi mở giao dịch ghi tại ngân hàng.
        banks = gateway.fetch_directory()
        # 2. Thay nguyên bản, kể cả danh sách rỗng khi toàn bộ bên nhận đã bị đình chỉ.
        save_directory(banks)
        return True
    except (httpx.HTTPError, OSError, ValueError, TypeError, UnsupportedAlgorithm, psycopg.Error, StoreMismatchError):
        logging.warning("Chưa đồng bộ được danh bạ NAPAS, giữ bản đã lưu.")
        return False


async def refresh_directory() -> None:
    while True:
        success = await asyncio.to_thread(sync_directory)
        await asyncio.sleep(300 if success else 10)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    async with asyncio.TaskGroup() as tasks:
        task = tasks.create_task(refresh_directory()) if get_settings().signing_key_file else None
        try:
            yield
        finally:
            if task:
                task.cancel()


app = FastAPI(title="Ngân hàng demo", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
app.include_router(switching_router)
app.mount("/static", StaticFiles(directory=DIRECTORY / "web" / "static", check_dir=False), name="static")


def cookie_name() -> str:
    # Trình duyệt không tách cookie theo cổng: các ngân hàng cùng chạy trên localhost phải dùng tên cookie riêng,
    # nếu không đăng nhập ngân hàng này sẽ ghi đè phiên của ngân hàng kia.
    return f"bank_demo_session_{get_settings().bank_code.lower()}"


DUMMY_PASSWORD = hash_password("dummy-password-for-timing")
type Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class Login(BaseModel):
    model_config = ConfigDict(extra="forbid")
    username: Text = Field(max_length=64)
    password: str = Field(min_length=1, max_length=128)


class TransferDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: UUID
    account_id: StrictInt = Field(gt=0)
    destination_bank: str = Field(pattern=BANK_CODE_PATTERN)
    destination_number: Text = Field(max_length=34)
    recipient_name: Text = Field(max_length=140)
    amount: StrictInt = Field(gt=0, le=999_999_999_999)
    memo: Annotated[str, StringConstraints(strip_whitespace=True)] = Field(default="", max_length=140)


class Transfer(TransferDraft):
    challenge_id: UUID
    otp: str = Field(pattern=r"^[0-9]{6}$")


class RecipientLookup(BaseModel):
    model_config = ConfigDict(extra="forbid")
    destination_bank: str = Field(pattern=BANK_CODE_PATTERN)
    account_number: str = Field(pattern=r"^[A-Za-z0-9-]{1,34}$")


@app.middleware("http")
async def protect_browser(request: Request, call_next):
    origin = request.headers.get("origin")
    if request.method not in {"GET", "HEAD"} and origin and origin != str(request.base_url).rstrip("/"):
        return JSONResponse(status_code=403, content={"detail": "Nguồn yêu cầu không hợp lệ."})
    response = await call_next(request)
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    parent = "http://localhost:38100" if get_settings().allow_dual_view and request.url.path == "/" else "'none'"
    response.headers["Content-Security-Policy"] = f"default-src 'self'; frame-ancestors {parent}; base-uri 'none'; form-action 'self'"
    return response


@app.exception_handler(StoreMismatchError)
@app.exception_handler(psycopg.Error)
async def database_failure(request: Request, error: psycopg.Error | StoreMismatchError) -> JSONResponse:
    return JSONResponse(status_code=503, content={"detail": "Kho demo chưa sẵn sàng. Hãy kiểm tra seed hoặc tải lại lịch sử trước khi gửi lại."})


def current_user(request: Request) -> dict:
    token = request.cookies.get(cookie_name(), "")
    with connect() as connection:
        row = connection.execute(
            "SELECT u.id, u.username, u.name, s.csrf, CASE WHEN st.user_id IS NULL THEN 'CUSTOMER' ELSE 'OPERATOR' END AS role "
            "FROM sessions s JOIN users u ON u.id=s.user_id LEFT JOIN staff st ON st.user_id=u.id WHERE s.token_hash=%s AND s.expires_at>%s",
            (token_hash(token), int(time.time())),
        ).fetchone()
    if row is None:
        raise HTTPException(401, "Vui lòng đăng nhập.")
    user = {**dict(row), "bank": get_settings().bank_code}
    if request.method != "GET" and not secrets.compare_digest(request.headers.get("X-CSRF-Token", "").encode(), user["csrf"].encode()):
        raise HTTPException(403, "Phiên gửi yêu cầu không hợp lệ.")
    return user


type User = Annotated[dict, Depends(current_user)]


@app.get("/", response_model=None)
def index() -> FileResponse | JSONResponse:
    # Giao diện React được build từ demo/src_bank/ui vào web/; thiếu bản build thì báo rõ thay vì lỗi 500.
    page = Path(DIRECTORY / "web/index.html")
    if not page.is_file():
        return JSONResponse(status_code=503, content={"detail": "Giao diện chưa được build: chạy npm ci && npm run build trong demo/src_bank/ui."})
    return FileResponse(page)


@app.get("/api/bank")
def bank() -> dict:
    settings = get_settings()
    with connect() as connection:
        receivers = receiver_directory(connection)
    return {
        "code": settings.bank_code,
        "name": settings.bank_name,
        "counterparties": list(receivers),
        "bank_names": receivers,
    }


@app.post("/api/login")
def login(data: Login, request: Request, response: Response) -> dict:
    # 1. Xác minh người dùng của chính ngân hàng này bằng mật khẩu scrypt.
    with connect(write=True) as connection:
        row = connection.execute("SELECT * FROM users WHERE username=%s", (data.username,)).fetchone()
        if not verify_password(data.password, row["password_hash"] if row else DUMMY_PASSWORD) or row is None:
            raise HTTPException(401, "Tên đăng nhập hoặc mật khẩu không đúng.")
        # 2. Đổi phiên, lưu hash token phía server và đặt cookie HttpOnly.
        connection.execute(
            "DELETE FROM sessions WHERE token_hash=%s OR expires_at<=%s", (token_hash(request.cookies.get(cookie_name(), "")), int(time.time()))
        )
        token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        connection.execute("INSERT INTO sessions VALUES (%s, %s, %s, %s)", (token_hash(token), row["id"], csrf, int(time.time()) + 28800))
        staff = connection.execute("SELECT 1 FROM staff WHERE user_id=%s", (row["id"],)).fetchone()
    role = "OPERATOR" if staff else "CUSTOMER"
    response.set_cookie(cookie_name(), token, httponly=True, secure=get_settings().secure_cookie, samesite="strict", max_age=28800)
    return {"id": row["id"], "bank": get_settings().bank_code, "name": row["name"], "csrf": csrf, "role": role}


@app.get("/api/session")
def session(user: User) -> dict:
    return user


@app.post("/api/logout")
def logout(user: User, request: Request, response: Response) -> dict:
    with connect(write=True) as connection:
        connection.execute("DELETE FROM sessions WHERE token_hash=%s", (token_hash(request.cookies.get(cookie_name(), "")),))
    response.delete_cookie(cookie_name(), secure=get_settings().secure_cookie, httponly=True, samesite="strict")
    return {"logged_out": True}


@app.get("/api/accounts")
def accounts(user: User) -> list[dict]:
    return banking.accounts(user["id"])


@app.get("/api/incoming")
def incoming(user: User) -> list[dict]:
    return banking.incoming(user["id"])


@app.get("/api/transfers")
def transfers(user: User) -> list[dict]:
    return banking.transfers(user["id"])


@app.get("/api/clearing")
def clearing(user: User, batch_id: UUID | None = None) -> dict:
    # Chỉ nhân viên vận hành ngân hàng xem nghĩa vụ bù trừ của ngân hàng; khách hàng không có quyền này.
    if user["role"] != "OPERATOR":
        raise HTTPException(403, "Chỉ nhân viên vận hành ngân hàng được xem báo cáo bù trừ.")
    result = gateway.clearing_report(str(batch_id) if batch_id else None)
    if result is None:
        raise HTTPException(503, "Chưa lấy được báo cáo bù trừ từ NAPAS. Thử lại sau.")
    if result.get("not_found"):
        raise HTTPException(404, "Không tìm thấy kỳ bù trừ của ngân hàng.")
    return result


@app.post("/api/recipient-lookup")
def recipient_lookup(data: RecipientLookup, user: User) -> dict:
    settings = get_settings()
    # 1. Chỉ khách hàng tra cứu người nhận ở ngân hàng khác trong danh sách kết nối của ngân hàng này.
    if user["role"] != "CUSTOMER":
        raise HTTPException(403, "Chỉ khách hàng được tra cứu người nhận.")
    with connect() as connection:
        if data.destination_bank == settings.bank_code or data.destination_bank not in receiver_directory(connection):
            raise HTTPException(422, "Ngân hàng nhận không hợp lệ.")
    # 2. Hỏi NAPAS bằng chữ ký của ngân hàng; tên do chính ngân hàng nhận trả về, không đoán phía giao diện.
    result = gateway.account_inquiry(data.destination_bank, data.account_number)
    if result is None:
        raise HTTPException(503, "Chưa kiểm tra được thông tin người nhận. Vui lòng thử lại.")
    if result["status"] == "REFUSED":
        raise HTTPException(409, "Ngân hàng nhận tạm thời không nhận giao dịch.")
    if result["status"] == "NOT_FOUND":
        raise HTTPException(404, "Không tìm thấy tài khoản người nhận.")
    return {"destination_bank": data.destination_bank, "account_number": data.account_number, "account_name": result["account_name"]}


def customer_only(user: dict) -> None:
    if user["role"] != "CUSTOMER":
        raise HTTPException(403, "Chỉ khách hàng được chuyển tiền.")


@app.post("/api/transfers/otp")
def transfer_otp(data: TransferDraft, user: User) -> dict:
    customer_only(user)
    return otp.issue(user, {**data.model_dump(), "request_id": str(data.request_id)})


@app.post("/api/transfers")
def transfer(data: Transfer, user: User) -> dict:
    customer_only(user)
    draft = {**data.model_dump(exclude={"challenge_id", "otp"}), "request_id": str(data.request_id)}
    # 1. Gửi lại cùng request_id sau khi mất kết nối: trả lệnh đã có (hoặc 409 nếu khác nội dung), không cần mã mới.
    if not banking.has_request(user, draft["request_id"]):
        # 2. Lệnh mới phải có OTP đúng, còn hạn, chưa dùng và khớp đúng nội dung đã xác nhận.
        otp.verify_and_consume(user, str(data.challenge_id), data.otp, draft)
    # 3. Giữ chỗ, ký và gửi NAPAS như trước.
    return banking.create_transfer(user, draft)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--seed", action="store_true", help="Tạo dữ liệu demo, không ghi đè dữ liệu cũ.")
    parser.add_argument("--add-customer", action="store_true", help="Thêm một khách hàng và tài khoản; mật khẩu đọc từ stdin.")
    parser.add_argument("--username")
    parser.add_argument("--name")
    parser.add_argument("--account")
    parser.add_argument("--balance", type=int, default=0)
    arguments = parser.parse_args()
    if arguments.seed:
        seed()
        print("Đã seed kho ngân hàng demo riêng; không thay đổi database NAPAS.")
    elif arguments.add_customer:
        if not (arguments.username and arguments.name and arguments.account):
            parser.error("--add-customer cần --username, --name và --account.")
        password = getpass.getpass("Mật khẩu: ") if sys.stdin.isatty() else sys.stdin.readline().rstrip("\r\n")
        created = add_customer(arguments.username, arguments.name, arguments.account, arguments.balance, password)
        print("Đã thêm khách hàng." if created else "Khách hàng đã tồn tại; không thay đổi dữ liệu.")
    else:
        settings = get_settings()
        uvicorn.run(app, host=settings.host, port=settings.port)
