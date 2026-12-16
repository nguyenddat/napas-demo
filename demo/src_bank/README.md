# Ngân hàng thành viên mô phỏng

**Đã triển khai**, cập nhật 13/12/2026. Ứng dụng web FastAPI tại `demo/src_bank/`, project uv `napas-bank-demo`.
Đây là hệ thống của **một ngân hàng thành viên** gửi/nhận lệnh qua NAPAS; **không phải** service `participants` quản lý thành viên tại trung tâm.
Chỉ dùng tài khoản và tiền giả. Không kết nối ngân hàng thật. Không import code gateway/participants/switching; chỉ gọi NAPAS qua HTTP.

**Cập nhật 13/12/2026 (luồng 2):** mỗi tiến trình là đúng một ngân hàng (`BANK_DEMO_BANK_CODE`) với kho PostgreSQL, khóa ký,
khóa kết nối NAPAS và cổng riêng. BANK_A đến BANK_E chạy dưới năm project Docker Compose độc lập.
Mỗi ngân hàng có container PostgreSQL riêng. Không dùng chung DB với NAPAS.

## Vai trò trong luồng thanh toán

| Vai trò | Thành phần | Mô tả |
| --- | --- | --- |
| Ngân hàng gửi | `banking.py`, `gateway.py` | Khách hàng tạo lệnh; giữ chỗ tiền, ký và gửi `pacs.008.001.08` tới gateway |
| Ngân hàng gửi | `reconciler.py` (tiến trình riêng) | Tra status có chữ ký qua gateway; ACCEPTED trừ sổ, REJECTED giải phóng giữ chỗ |
| Ngân hàng nhận | `switching.py` (`/internal/switch/credits`) | NAPAS gửi lệnh ghi có; kiểm tra tài khoản trong sổ riêng, ghi có chống trùng |
| Onboarding | `onboard.py` | Đăng nhập cổng thành viên NAPAS, nhận khóa một lần, chứng minh sở hữu khóa |
| Vận hành ngân hàng | `main.py` (`/api/clearing`), người dùng `ops` | Xem nghĩa vụ bù trừ của ngân hàng theo kỳ qua `POST /v1/gateway/clearing-report` có chữ ký (luồng 3) |

Biểu đồ đầy đủ: [sequence thanh toán](../../docs/services/switching/handbook/modules/payments/sequence-thanh-toan.puml),
[báo cáo bù trừ](../../docs/services/gateway/handbook/modules/ingress/sequence-bao-cao-bu-tru.puml).

Mỗi kho seed thêm nhân viên vận hành `ops` (bảng `staff`, không có tài khoản khách hàng). Seed lặp tạo bảng `staff`
cho kho cũ mà không đổi dữ liệu khác. Giao diện của `ops` chỉ hiện bảng “Báo cáo bù trừ NAPAS”; khách hàng gọi `/api/clearing` bị 403.

## Dữ liệu mẫu của ngân hàng

Mỗi ngân hàng có ba khách hàng demo và nhân viên `ops`. Lệnh `--seed` nâng cấp lược đồ bằng
[Alembic của ngân hàng](database/alembic.ini), rồi tạo tài khoản còn thiếu. Lịch sử `bank_alembic_version` độc lập
với NAPAS. Revision [bank_001](database/migrations/versions/bank_001_initial.py) tạo các bảng tài khoản, phiên,
OTP, lệnh chuyển, kết quả đối soát và ghi có. Số tiền dùng BIGINT theo VND. Không có bước nhập dữ liệu SQLite.
Volume cũ `bank-data` được giữ nguyên, không còn được gắn vào ứng dụng.

Compose dùng `postgres:18-alpine` với volume `bank-postgres` và mạng riêng theo từng project, không mở cổng DB ra host.
Chỉ khởi tạo cơ sở dữ liệu và tài khoản, chạy từ gốc trong Ubuntu:

```bash
export HOST_BRIDGE_IP=$(docker network inspect bridge -f '{{(index .IPAM.Config 0).Gateway}}')
for b in a b c d e; do
  docker compose -f deploy/bank/compose.yaml --env-file deploy/bank/bank-$b.env run --rm --build seed
  docker exec napas-bank-$b-postgres-1 psql -U bank -d bank -c 'SELECT number, balance FROM accounts'
done
```

Mỗi lần ghi, tiến trình khóa dòng `bank_meta` của ngân hàng bằng `SELECT ... FOR UPDATE` đến hết giao dịch.
Điều này giữ thứ tự kiểm tra trùng và cập nhật số dư khi có nhiều tiến trình ghi. Giới hạn của mô hình demo là
các giao dịch ghi trong một ngân hàng phải chờ nhau. Khi mã ngân hàng không khớp, thao tác bị từ chối.

```plantuml
@startuml
actor "Người vận hành" as Op
participant "demo/src_bank --seed" as Seed
participant Alembic
database "PostgreSQL ngân hàng" as DB
Op -> Seed : Khởi tạo một ngân hàng từ BANK_A đến BANK_E
Seed -> Alembic : upgrade head
Alembic -> DB : BEGIN, kiểm tra kho, khóa migration và nâng cấp
alt Sai kho NAPAS hoặc lỗi DDL
  Alembic -> DB : ROLLBACK
  Alembic --> Seed : Lỗi
  Seed --> Op : Dừng
else Thành công
  Alembic -> DB : COMMIT
  Alembic --> Seed : Đã nâng cấp
  Seed -> DB : BEGIN, tạo mã chủ kho nếu thiếu, SELECT FOR UPDATE
  DB --> Seed : Mã ngân hàng
  alt Sai ngân hàng
    Seed -> DB : ROLLBACK
    Seed --> Op : Từ chối
  else Đúng ngân hàng
    Seed -> DB : Bổ sung tài khoản mẫu, cập nhật mật khẩu và thu hồi phiên khi đổi mật khẩu
    alt Xung đột hoặc lỗi ghi
      Seed -> DB : ROLLBACK
      Seed --> Op : Báo lỗi
    else Thành công
      Seed -> DB : COMMIT
      Seed --> Op : Hoàn tất
    end
  end
end
@enduml

## Thao tác hai ngân hàng trên một trang

Trang demo chạy cùng deployment `napas-bank-a` khi khởi động các ngân hàng bằng [Docker Compose](../../docs/handbook/docker-local.md).
Tệp `bank-a.env` bật profile `dual-view` cho service `demo`.

Mở [trang demo](http://localhost:38100/) hoặc URL HTTPS được VS Code cấp cho cổng 38100. Trang hiển thị BANK_A và BANK_B ban đầu.
Chọn hai ngân hàng khác nhau trong danh sách A–E. Mỗi khung dùng phiên của chính ngân hàng trên trình duyệt,
kể cả khi ngân hàng đã mở ở tab khác. Đổi ngân hàng hay tải lại chỉ làm mới khung đó và có thể mất nội dung chưa gửi.
Trên màn hình hẹp, hai khung xếp dọc. Bỏ chọn “Vừa màn hình” để dùng kích thước gốc.

Nginx phục vụ trang demo và chuyển tiếp giao diện, tệp tĩnh và API trình duyệt qua các đường dẫn `/bank-a/` đến `/bank-e/`.
Mở từ xa chỉ cần forward 38100 cho trang demo. Đặt `NAPAS_DEMO_PUBLIC_ORIGIN` thành origin HTTPS riêng của cổng 38100
(ví dụ `https://ten-tunnel-38100.asse.devtunnels.ms`, không có dấu gạch chéo cuối) rồi tạo lại service `demo` để dùng đăng nhập
và các thao tác ghi qua tunnel. Các endpoint adapter `/internal` của ngân hàng chỉ phục vụ kết nối nội bộ của demo.

```plantuml
@startuml
actor "Trình duyệt" as Browser
participant "Nginx demo :38100" as Demo
participant "Ứng dụng ngân hàng đã chọn" as Bank
Browser -> Demo: GET /bank-b/
Demo -> Bank: GET /
Bank --> Demo: HTML React
Demo --> Browser: HTML cho phép nhúng cùng origin
Browser -> Demo: POST /bank-b/api/login + Origin
Demo -> Bank: POST /api/login + Origin được chuẩn hóa
alt Origin ngoài danh sách
  Bank --> Browser: 403 qua Nginx
else Origin hợp lệ
  Bank --> Browser: Kết quả đăng nhập và cookie BANK_B qua Nginx
end
@enduml
```

Dừng riêng trang xem bằng `docker compose -f deploy/bank/compose.yaml --env-file deploy/bank/bank-a.env stop demo`.
Nếu đã chạy trang xem bằng deployment cũ, dừng container `napas-bank-view-demo-1` để giải phóng cổng 38100 trước khi khởi động BANK_A.

## Chạy demo

Cách nhanh nhất là Docker, mỗi ngân hàng một deployment: [môi trường Docker dev](../../docs/handbook/docker-local.md).
Chạy tay từ gốc repository, Python 3.12, mỗi ngân hàng một bộ biến môi trường:

```powershell
uv sync --locked --all-packages
$env:BANK_DEMO_BANK_CODE = 'BANK_A'; $env:BANK_DEMO_PORT = '8010'
# PostgreSQL riêng đã tạo trước, tài khoản có quyền tạo bảng. Thay các giá trị mẫu.
$env:BANK_DEMO_DATABASE_URL = "postgresql://user:password@127.0.0.1:5432/bank_a"
# Build giao diện một lần (Node 22+); bản build ghi vào demo/src_bank/web, FastAPI phục vụ tại "/" và "/static".
npm ci --prefix demo/src_bank/ui; npm run build --prefix demo/src_bank/ui
uv run --locked --directory demo/src_bank python main.py --seed
uv run --locked --directory demo/src_bank python main.py
```

Chưa build giao diện thì `GET /` trả 503 kèm hướng dẫn; API và adapter NAPAS vẫn chạy. Image Docker tự build giao diện trong stage Node riêng.

| Ngân hàng | Người dùng | Tài khoản | Số dư sổ ban đầu |
| --- | --- | --- | --- |
| A–E | `0967231469` (NGUYEN DINH DAT) | `0967231469` | 100.000.000 VND |
| A–E | `0867226364` (NGUYEN DINH DAT) | `0867226364` | 100.000.000 VND |
| A–E | `0392035115` (NGUYEN CHI MINH HIEU) | `0392035115` | 100.000.000 VND |

Tài khoản NGUYEN CHI MINH HIEU dùng giao diện đỏ nhạt sau đăng nhập. Đăng xuất sẽ trở về màu xanh mặc định.

Mật khẩu công khai **chỉ cho dữ liệu demo**: `1` cho cả ba khách hàng và `ops`.
Seed lại đưa mật khẩu của bốn tài khoản mẫu về `1` và thu hồi phiên nếu mật khẩu thay đổi.
Số dư, lịch sử và tài khoản thêm thủ công vẫn giữ nguyên. Mỗi kho ghi nhận mã ngân hàng sở hữu và từ chối seed bằng mã khác.

Thêm khách hàng vào kho đã seed (mật khẩu đọc từ stdin, hoặc hỏi ẩn khi chạy trong terminal; không truyền trên dòng lệnh):

```bash
printf '%s\n' "$MAT_KHAU" | docker compose -f deploy/bank/compose.yaml --env-file deploy/bank/bank-a.env exec -T bank \
  python main.py --add-customer --username 0900000001 --name "NGUYEN VAN A" --account 0900000001 --balance 100000000
```

Lệnh chỉ thêm vào kho thuộc đúng `BANK_DEMO_BANK_CODE`. Nếu cùng tên đăng nhập và số tài khoản đã có thì báo đã tồn tại,
không ghi đè. Nếu một trong hai đã thuộc người dùng khác thì lệnh từ chối. Số tài khoản theo `^[A-Za-z0-9-]{4,34}$`.

## Kết nối NAPAS

Gateway mặc định bắt buộc chữ ký `LOCAL_ED25519` envelope V2 (có dòng `Idempotency-Key`) và tra cứu ACTIVE/current key ở participants.
Ngân hàng phải được NAPAS phê duyệt, nhận khóa, chứng minh sở hữu khóa và được kích hoạt ACTIVE:

1. NAPAS phê duyệt hồ sơ và cấp mật khẩu cổng thành viên (bàn giao ngoài hệ thống).
2. Ngân hàng chạy `python onboard.py`: đăng nhập cổng thành viên (`BANK_DEMO_PORTAL_URL`), nhận PEM một lần vào
   `BANK_DEMO_SIGNING_KEY_FILE` (quyền 0600, lần chạy lại dùng tệp đã có), ký challenge chứng minh sở hữu.
3. NAPAS kích hoạt ACTIVE. Từ đây gateway chấp nhận lệnh ký của ngân hàng.

Khi có cấu hình tệp ký, tiến trình HTTP tự [đồng bộ danh bạ](../../docs/services/gateway/handbook/modules/ingress/api-danh-ba-ngan-hang.md)
ngay khi khởi động và mỗi 5 phút sau lần thành công. Nếu chưa nhận khóa, chưa kích hoạt hoặc lỗi mạng, thử lại sau 10 giây.
Danh bạ lưu dưới khóa `receiver_directory` trong `bank_meta` của ngân hàng, dạng JSON ánh xạ mã sang tên.
Không cần migration hoặc seed lại. Lần đầu chưa đồng bộ thì danh sách trống. Kiểm tra bằng `GET /api/bank`.

NAPAS gọi adapter của ngân hàng bằng `X-Switch-Key` khớp `BANK_DEMO_SWITCH_KEY`; mỗi ngân hàng một khóa riêng,
NAPAS giữ cùng giá trị trong `NAPAS_SWITCHING_BANK_KEYS[mã]` và base URL trong `NAPAS_SWITCHING_BANK_ENDPOINTS[mã]`.

Chỉ với fixture/kiểm tra ingress legacy trên loopback, dữ liệu giả, mới đặt rõ `NAPAS_LOCAL_SIGNED_INGRESS=false` ở gateway.
Đây là **demo UNSIGNED không an toàn**; gateway vẫn yêu cầu cả hai ngân hàng ACTIVE. Bên nhận không ACTIVE trả 422, demo ghi `REJECTED`
và giải phóng giữ chỗ; participants không phản hồi trả 503, demo giữ `UNKNOWN` ([kịch bản tích hợp](tests/integration_local.py)).
Legacy unsigned không có status ký nên reconciler không chạy được; lệnh `RECEIVED` giữ chỗ tới khi đối soát ngoài hệ thống.

| Biến | Mặc định | Ý nghĩa |
| --- | --- | --- |
| `BANK_DEMO_BANK_CODE`, `BANK_DEMO_BANK_NAME` | `BANK_A`, `Ngân hàng mô phỏng A` | Mã thành viên và tên hiển thị của tiến trình này |
| `BANK_DEMO_COUNTERPARTY_BANKS` | `[]` | Chỉ cho fixture legacy không cấu hình tệp ký. Chế độ ký luôn bỏ qua danh sách này, kể cả khi lỗi kết nối. |
| `BANK_DEMO_DATABASE_URL` | Bắt buộc | PostgreSQL riêng của ngân hàng này, không trỏ vào DB NAPAS hoặc kho ngân hàng khác |
| `BANK_DEMO_GATEWAY_URL` | `http://127.0.0.1:8000` | Base URL gateway; chỉ cấu hình phía server |
| `BANK_DEMO_GATEWAY_TIMEOUT` | `5` giây, tối đa 60 | Timeout HTTP tới gateway |
| `BANK_DEMO_SIGNING_KEY_FILE` | Không có | PEM Ed25519 phía server của ngân hàng, dùng ký lệnh và tra cứu status |
| `BANK_DEMO_SWITCH_KEY` | Không có | Khóa NAPAS dùng gọi adapter, 32–512 ký tự; thiếu thì adapter trả 503 |
| `BANK_DEMO_RECONCILE_INTERVAL` | `3` giây | Chu kỳ reconciler tra cứu status |
| `BANK_DEMO_PORTAL_URL`, `BANK_DEMO_PORTAL_ORIGIN`, `BANK_DEMO_MEMBER_PASSWORD` | Không có | Chỉ cho `onboard.py`: cổng thành viên NAPAS và mật khẩu được cấp |
| `BANK_DEMO_HOST`, `BANK_DEMO_PORT` | `127.0.0.1`, `8010` | Địa chỉ/cổng, vừa là giao diện khách hàng vừa là adapter NAPAS |
| `BANK_DEMO_SECURE_COOKIE` | `false` | Cho phép cookie trên HTTP loopback; cần true khi dùng HTTPS |
| `BANK_DEMO_FAULT_CREDIT_RESPONSE_DELAY` | `0` (tắt), tối đa 60 giây | **Chỉ để kiểm thử mất phản hồi.** Adapter ghi có và commit xong mới chờ số giây này rồi trả lời; đặt lớn hơn timeout switching (5 giây) để NAPAS ghi UNKNOWN rồi gửi lại cùng Idempotency-Key. Lần phát lại không bị trễ. Docker: `BANK_DEMO_FAULT_CREDIT_RESPONSE_DELAY=8 docker compose -f deploy/bank/compose.yaml --env-file deploy/bank/bank-b.env up -d bank` |

## Chức năng và trạng thái tiền

Đăng nhập → xem tài khoản → chọn ngân hàng nhận → nhập số tài khoản, tên người nhận tự hiện sau khi [tra cứu qua NAPAS](../../docs/services/gateway/handbook/modules/ingress/api-tra-cuu-nguoi-nhan.md)
→ nhập số tiền nguyên VND và lời nhắn → [xác thực OTP](#xác-thực-otp-khi-chuyển-tiền) → gửi → theo dõi lịch sử và tiền đến.
Ngân hàng gửi không biết sổ của ngân hàng nhận; tài khoản nhận sai bị ngân hàng nhận từ chối (`ACCOUNT_NOT_FOUND`) và tiền được giải phóng.
Không hỗ trợ chuyển nội bộ ngân hàng. Lịch sử và tiền đến gồm tối đa 100 mục gần nhất; giao diện tự làm mới mỗi 5 giây.

**Số dư khả dụng = số dư sổ − tổng tiền đang giữ chỗ của lệnh chưa có kết quả cuối.**

| Trạng thái gateway (`status`) | Kết quả NAPAS (`payment_status`) | Tiền |
| --- | --- | --- |
| `SUBMITTING` | — | Giữ; quá 10 giây chưa có receipt thì reconciler gửi lại cùng bytes/Idempotency-Key |
| `UNKNOWN` (không có receipt) | — | Giữ, không tự giải phóng; reconciler gửi lại an toàn cùng bytes/Idempotency-Key (lệnh cũ không có khóa vẫn đối soát tay) |
| `REJECTED` (413/415/422 tại gateway) | — | Giải phóng |
| `RECEIVED` | chưa có (PROCESSING/UNKNOWN tại NAPAS) | Giữ, reconciler tra lại |
| `RECEIVED` | `ACCEPTED` | Trừ sổ đúng số đã giữ, hết giữ chỗ; người nhận đã được ghi có |
| `RECEIVED` | `REJECTED` (ví dụ tài khoản nhận sai, bên nhận bị đình chỉ) | Giải phóng, sổ không đổi |

`ACCEPTED` chưa phải quyết toán liên ngân hàng; bù trừ (luồng 3) và quyết toán (luồng 4) do service settlement của NAPAS thực hiện.

## Giao diện khách hàng

**Đã triển khai**, cập nhật 13/12/2026. `ui/` là project Vite + React 19 + TypeScript + Tailwind CSS v4, dùng shadcn/ui (style `base-nova`)
và component Hairline UI (`password-input`, `input`, `field`) cài qua shadcn CLI; mã component nằm trong `ui/src/components`.
Bản build (`npm run build`) ghi vào `web/` (không commit); FastAPI không đổi hợp đồng API, cookie, CSRF hoặc CSP `default-src 'self'`.
Font Be Vietnam Pro đóng gói cùng bản build, không tải tài nguyên ngoài.

Thiết kế ưu tiên màn hình điện thoại (kiểm tra ở 440×956, iPhone 16 Pro Max); màn hình rộng hiển thị trong khung cùng chiều rộng.
Giao diện trình bày như sản phẩm thật: không hiển thị ghi chú kỹ thuật, tài khoản thử nghiệm hoặc mã hồ sơ gateway (tài khoản demo xem bảng ở trên).
Component Hairline dùng thêm: `liquid-tabs` (thanh điều hướng dưới), `number-roll` (số dư), `segmented-control` (lọc lịch sử), `amount-field` (số tiền), `steps` (tiến trình chuyển tiền), `code-input` (ô OTP).

| Màn hình | Thành phần | Nội dung |
| --- | --- | --- |
| Đăng nhập | `components/bank/login-screen.tsx` | Tên đăng nhập, mật khẩu, lỗi từ server |
| Trang chủ | `components/bank/customer-home.tsx`, `balance-card.tsx` | Số dư khả dụng (ẩn/hiện, tạm giữ khi có), thao tác nhanh, 5 giao dịch gần nhất, sheet "Nhận tiền" sao chép số tài khoản |
| Chuyển tiền | `components/bank/transfer-view.tsx`, `sms-banner.tsx` | Toàn màn hình, 4 bước có thanh tiến trình (`steps`): chọn ngân hàng → số tài khoản (Enter/✓ hoặc rời ô nhập thì tra cứu, có tên thì tự sang bước sau) → số tiền và lời nhắn → OTP 6 số (`code-input`, tin nhắn mô phỏng ở đầu màn hình, chạm để điền) → biên lai tự cập nhật trạng thái (hỏi lại mỗi 1,5 giây, tối đa khoảng 60 giây) đến khi NAPAS chốt Thành công/Không thành công |
| Lịch sử | `components/bank/activity.tsx` | Gửi và nhận gộp theo ngày, lọc Tiền đi/Tiền đến, sheet chi tiết giao dịch |
| Vận hành | `components/bank/operator-clearing.tsx` | Các phiên bù trừ, vị thế ròng và giao dịch từng phiên |

Trạng thái cho khách hàng: `ACCEPTED` → Thành công; `RECEIVED`/`SUBMITTING` → Đang xử lý; `UNKNOWN` → Đang xác minh (tiền vẫn tạm giữ,
không thực hiện lại); `REJECTED` → Không thành công (đã hoàn tiền giữ). "Đang xử lý" không phải chuyển thành công.
Giao diện tự làm mới mỗi 5 giây. Phát triển bằng `npm run dev --prefix demo/src_bank/ui` (proxy `/api` tới `127.0.0.1:8010`).

## Xác thực OTP khi chuyển tiền

**Đã triển khai**, 13/12/2026, trong ngân hàng gửi; NAPAS không tham gia và không biết mã OTP.
Đây là xác thực khách hàng của ngân hàng, tách khỏi chữ ký thành viên tại gateway và phiên operator.

- `POST /api/transfers/otp` kiểm tra lệnh như khi tạo thật (tài khoản của chính khách hàng, ngân hàng nhận, số dư khả dụng)
  rồi phát mã 6 số ngẫu nhiên (`secrets`). Kho chỉ lưu SHA-256 của salt ngẫu nhiên + mã, không lưu mã.
- Mã gắn với dấu vân tay SHA-256 của nội dung lệnh (`request_id`, tài khoản, ngân hàng/số tài khoản nhận, tên, số tiền, lời nhắn).
  Đổi bất kỳ trường nào thì mã cũ không dùng được.
- Hiệu lực 180 giây, tối đa 5 lần nhập sai, dùng một lần. Phát mã mới thay mọi mã chưa dùng của khách hàng.
- `POST /api/transfers` kiểm tra và đánh dấu đã dùng mã trong transaction khóa ghi, sau đó mới giữ chỗ và gửi NAPAS.
  Sai mã ghi nhận lượt thử rồi trả 422. Mã hết hạn, đã dùng, sai quá số lần hoặc không khớp nội dung lệnh trả 410.
- Gửi lại cùng `request_id` đã tạo lệnh (mất kết nối sau khi gửi) trả lệnh cũ mà không cần mã mới. Không có lệnh mới nào được tạo.
- Nhân viên vận hành (`ops`) bị 403.

**Kênh giao mã là mô phỏng:** demo chưa có SMS/Smart OTP nên `demo_code` trả về cho giao diện. Giao diện hiển thị mã như một tin nhắn đến
trên điện thoại; chạm vào tin nhắn thì mã tự điền. Trả mã trong phản hồi API là **không an toàn cho sản phẩm thật**: bất kỳ ai giữ phiên
đăng nhập đều nhận được mã. Khi tích hợp kênh thật phải bỏ trường này. Chưa giới hạn số lần xin mã; mã không giữ chỗ tiền.

```plantuml
@startuml
title Xác thực OTP khi chuyển tiền tại ngân hàng gửi (đã triển khai, kênh giao mã mô phỏng)
actor "Khách hàng" as C
participant "Giao diện\n(transfer-view)" as UI
participant "Ngân hàng gửi\nmain.py / otp.py" as API
database "PostgreSQL\n(otp_challenges, transfers)" as DB
participant "Gateway NAPAS" as G

C -> UI: nhập số tiền, lời nhắn, bấm Tiếp tục
UI -> API: POST /api/transfers/otp (phiên + CSRF, nội dung lệnh + request_id)
API -> DB: khóa dòng bank_meta bằng SELECT FOR UPDATE; kiểm tra tài khoản/ngân hàng nhận/số dư
alt lệnh không hợp lệ
  API --> UI: 404 / 409 / 422 (rollback)
else hợp lệ
  API -> DB: xóa mã chưa dùng; INSERT hash(salt+mã), dấu vân tay, hết hạn 180 giây; COMMIT
  API --> UI: challenge_id, expires_in, demo_code
  UI --> C: tin nhắn mô phỏng chứa mã
end
C -> UI: nhập 6 số (hoặc chạm tin nhắn)
UI -> API: POST /api/transfers (nội dung + challenge_id + otp)
alt request_id đã có lệnh
  API -> DB: đọc lệnh cũ
  API --> UI: 200 lệnh cũ (hoặc 409 nếu khác nội dung)
else lệnh mới
  API -> DB: khóa dòng bank_meta bằng SELECT FOR UPDATE; đọc thử thách của chính khách hàng
  alt không có / đã dùng / hết hạn / sai ≥5 lần / khác dấu vân tay
    API --> UI: 410 lấy mã mới (rollback)
  else sai mã
    API -> DB: attempts + 1; COMMIT
    API --> UI: 422 còn N lần thử
  else đúng mã
    API -> DB: consumed_at = now; COMMIT
    API -> DB: giữ chỗ tiền, ghi SUBMITTING (transaction riêng)
    API -> G: gửi pacs.008 đã ký
    G --> API: RECEIVED / REJECTED / lỗi
    API -> DB: lưu trạng thái tiếp nhận
    API --> UI: 200 lệnh (biên lai "Đang xử lý" nếu RECEIVED)
  end
end
@enduml
```

Mã được đánh dấu đã dùng trước khi giữ chỗ tiền. Nếu bước giữ chỗ bị từ chối (ví dụ số dư vừa thay đổi), khách hàng cần mã mới.

## Pipeline, lưu trữ và chống trùng

`main.py` HTTP/auth; `banking.py` điều phối chuyển tiền, chốt kết quả; `store.py` kho dữ liệu; `security.py` hash;
`gateway.py` tạo XML, ký và gọi gateway; `switching.py` adapter nhận lệnh ghi có; `reconciler.py`, `onboard.py` tiến trình riêng;
`ui/` là giao diện React.


Gửi lệnh:

1. Kiểm tra phiên, CSRF và dữ liệu. Backend xác định người dùng từ phiên; không tin danh tính từ body.
2. `khóa dòng bank_meta bằng SELECT FOR UPDATE`: kiểm tra `request_id`, quyền tài khoản, ngân hàng nhận nằm trong danh sách và số dư khả dụng.
3. Ghi lệnh `SUBMITTING`, giữ chỗ nguyên tử rồi commit trước khi gọi HTTP.
4. Tạo XML `pacs.008.001.08` với UETR UUIDv4 cố định của lệnh, ký envelope V2 bằng PEM của chính ngân hàng
   kèm `Idempotency-Key` cố định của lệnh (cả hai sinh khi tạo lệnh, lưu ở `transfers.uetr`/`transfers.idempotency_key`), gửi gateway.
5. Đọc đúng hợp đồng: 201 `RECEIVED`/`PENDING` (kể cả phát lại) hoặc 409 `INGRESS_DUPLICATE_MESSAGE` (dùng `receipt_id` cũ) là `RECEIVED`;
   413/415 hoặc 422 khác `IDEMPOTENCY_KEY_REUSED` là `REJECTED` (giải phóng); còn lại là `UNKNOWN`, giữ tiền.
   Lưu kết quả bằng transaction riêng, chỉ cập nhật lệnh còn `SUBMITTING`/`UNKNOWN` chưa có receipt.
6. Không gửi lại trong request của khách hàng. `reconciler.resubmit_once` (mỗi vòng tối đa 20 lệnh, chờ 10 giây) gửi lại lệnh
   `SUBMITTING`/`UNKNOWN` chưa có receipt với đúng bytes và khóa cũ, nonce mới: NAPAS phát lại receipt nếu lần trước đã commit,
   hoặc tiếp nhận lần đầu; không thể tạo lệnh thứ hai. Xem [Idempotency-Key](../../docs/handbook/idempotency.md).

Nhận lệnh ghi có (`POST /internal/switch/credits`):

1. Chỉ nhận lệnh có `destination_bank` là ngân hàng này và ngân hàng gửi khác ngân hàng này (sai trả 422).
2. Bắt buộc header `Idempotency-Key` (thiếu/sai 400). `khóa dòng bank_meta bằng SELECT FOR UPDATE`: cùng khóa cùng nội dung trả kết quả đã ghi kèm `Idempotent-Replayed: true`,
   khác nội dung 422 `IDEMPOTENCY_KEY_REUSED`; sau đó chống trùng theo `payment_id` hoặc ngân hàng gửi/MsgId: cùng nội dung trả lại kết quả cũ, khác nội dung trả 409.
3. Tài khoản nhận tồn tại và trong hạn mức thì ghi có; ghi `incoming_credits` cùng transaction rồi trả `ACCEPTED/REJECTED` + `reference`.

Chốt kết quả (reconciler): chỉ lấy lệnh `RECEIVED` có receipt chưa có kết quả; gọi `POST /v1/gateway/status` có chữ ký;
`ACCEPTED/REJECTED` kèm `payment_id` thì `banking.finalize` ghi `transfer_outcomes` và trừ sổ (nếu ACCEPTED) trong một transaction khóa ghi,
chạy đồng thời vẫn chốt đúng một lần. Trạng thái khác hoặc lỗi mạng giữ nguyên.

Kho có `bank_meta`, `users`, `accounts`, `sessions`, `transfers`, `transfer_outcomes`, `incoming_credits`, `otp_challenges`; khóa ngoại bật mỗi connection.
Kiểm tra revision sau khi cấu hình URL bằng `uv run --locked --directory demo/src_bank alembic -c database/alembic.ini current`.
Chạy lại `--seed` giữ nguyên số dư và lịch sử.

Tiền lưu nguyên theo VND. Browser giữ mã ý định trong sessionStorage, tái dùng khi nội dung không đổi.

## Auth, API và giới hạn bảo mật

Mật khẩu lưu scrypt (salt ngẫu nhiên, N=16384, r=8, p=1). Token phiên ngẫu nhiên lưu hash SHA-256 trong DB,
cookie HttpOnly/SameSite=Strict, hết hạn sau 8 giờ; đăng nhập thay phiên cũ và đăng xuất xóa phiên phía server.
Tên cookie gắn mã ngân hàng (`bank_demo_session_bank_a`, `bank_demo_session_bank_b`): trình duyệt không tách cookie theo cổng,
nên các ngân hàng cùng chạy trên `localhost` phải dùng tên riêng để đăng nhập bên này không ghi đè phiên bên kia.
Các thao tác sau đăng nhập cần header CSRF từ phiên; POST khác Origin bị từ chối. Không bật CORS.
UI React hiển thị dữ liệu qua JSX (tự escape, không dùng HTML thô); CSP chỉ cho tài nguyên cùng origin.

| API | Quyền / nội dung |
| --- | --- |
| `GET /api/bank` | Công khai trong demo, trả mã, tên ngân hàng, danh sách mã nhận `counterparties` và tên theo mã `bank_names` |
| `POST /api/login` | `username`, `password` của ngân hàng này; trả phiên công khai và CSRF |
| `GET /api/session`, `POST /api/logout` | Phiên (+ CSRF khi POST); `role` là `CUSTOMER` hoặc `OPERATOR` |
| `GET /api/accounts` | Sổ/giữ chỗ/khả dụng của chính mình |
| `GET /api/transfers` | Lệnh đã gửi, kèm `payment_status`, `payment_id` khi đã chốt |
| `GET /api/incoming` | Tiền đến vào tài khoản của chính mình |
| `POST /api/recipient-lookup` | Phiên khách hàng + CSRF; `destination_bank`, `account_number`. Ký và hỏi NAPAS, trả tên do ngân hàng nhận trả về; 404 không có tài khoản, 409 ngân hàng nhận chưa hoạt động, 503 chưa tra cứu được |
| `POST /api/transfers/otp` | Phiên khách hàng + CSRF; nội dung lệnh như dưới (không có `challenge_id`/`otp`). Kiểm tra như khi tạo lệnh rồi phát mã; trả `challenge_id`, `expires_in`, `demo_code` |
| `POST /api/transfers` | Phiên khách hàng + CSRF; UUID `request_id`, `account_id`, `destination_bank`, `destination_number`, `recipient_name`, integer `amount`, `memo` ≤140, `challenge_id`, `otp` 6 số |
| `GET /api/clearing[?batch_id=UUID]` | Phiên nhân viên `ops`; ký và gọi báo cáo bù trừ gateway, trả kỳ/nghĩa vụ/giao dịch của chính ngân hàng; chưa có khóa ký 503 |
| `POST /internal/switch/credits`, `GET /internal/switch/ready` | Chỉ NAPAS, `X-Switch-Key` |
| `POST /internal/switch/accounts/inquiry` | Chỉ NAPAS, `X-Switch-Key`; trả `FOUND` + tên hiển thị không dấu hoặc `NOT_FOUND`, không trả số dư |

Lỗi: 401 sai/chưa đăng nhập; 403 sai CSRF/Origin; 404 tài khoản gửi không thuộc người dùng;
409 thiếu tiền hoặc request_id khác nội dung; 422 dữ liệu sai hoặc sai mã OTP (còn lượt); 410 mã OTP hết hạn, đã dùng, sai quá 5 lần
hoặc không khớp nội dung lệnh; 503 kho lỗi. Không trả exception SQL/gateway thô.

Chưa có MFA, rate limit đăng nhập, IAM, TLS, HSM hoặc mã hóa DB. Tài khoản demo công khai, chỉ chạy local.
Browser không giữ private key hoặc khóa NAPAS. Không dùng ứng dụng này như core banking hoặc mở ra Internet.

## Kiểm thử và bằng chứng

Đặt `NAPAS_TEST_DATABASE_URL` tới PostgreSQL thử nghiệm cho phép tạo database tạm. Mỗi kho ngân hàng
và trung tâm có database thử riêng, tự dọn sau khi chạy.

```powershell
uv run --locked --directory demo/src_bank python -m unittest discover -s tests -v
uv run --locked --directory demo/src_bank python tests/integration_local.py
uv run --locked python -m compileall -q database services demo/src_bank ops
```

`test_demo.py`: auth chỉ trong ngân hàng này, hết hạn/đăng xuất, CSRF/Origin, ownership, đầu vào, retry/conflict,
cạnh tranh số dư, giữ tiền khi crash/unknown, seed lặp, kho thuộc một ngân hàng và từ chối sai ngân hàng, hợp đồng gateway.
`test_switching.py`: adapter ghi có (khóa sai, sai ngân hàng, đúng một lần khi đồng thời, 409 khác nội dung, tài khoản sai/vượt hạn mức),
status ký đúng envelope và gắn receipt, reconciler chốt ACCEPTED đúng một lần khi chạy đồng thời, REJECTED giải phóng,
trạng thái chưa cuối giữ tiền, lỗi signer không gửi unsigned.

`tests/integration_local.py` chạy HTTP thật với ngân hàng BANK_A, gateway và participants (legacy unsigned có chủ ý).
Luồng hai ngân hàng đầy đủ được kiểm tra bởi `services/switching/tests/integration_local.py` và kịch bản Docker.
Chưa kiểm tra ngân hàng thật, HSM, tra soát/hoàn trả hoặc triển khai nhiều máy.
