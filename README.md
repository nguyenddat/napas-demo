# Demo BANK_A, BANK_B và NHNN trên EC2

Docker Compose chạy hai ngân hàng, hai tiến trình đối soát, trang xem hai ngân hàng cùng lúc và bảng NHNN chỉ đọc. Gateway, switching và settlement chạy trên EC2 app. Các ngân hàng dùng lại `napas_bank_a` và `napas_bank_b` trên EC2 DB qua TLS xác minh CA.

## 1. Cấu hình EC2 app

Chạy `bash wire-app.sh <IP-riêng-EC2-demo>` từ bản clone của repo này trên EC2 app. Script dùng khóa đã nhận lúc seed, tạo khóa adapter riêng và khai báo danh bạ switching. Security group app cần cho phép TCP `30800` và `30803` từ IP riêng EC2 demo.

## 2. Chạy Docker trên EC2 demo

Đặt `.env` ngoài Git với `NAPAS_DB_PRIVATE_IP`, `NAPAS_APP_PRIVATE_IP`, `NAPAS_DEMO_PRIVATE_IP`, `NAPAS_DEMO_PUBLIC_ORIGIN`, `BANK_DB_PASSWORD`, `BANK_A_SWITCH_KEY` và `BANK_B_SWITCH_KEY`. Chép khóa ngân hàng đã onboarding vào `secrets/BANK_A.pem` và `secrets/BANK_B.pem`. Giữ `.env` và khóa ở chế độ `0600`. Không chạy lại onboarding để thay khóa đã đăng ký.

```bash
sudo docker compose build bank-a nhnn
sudo docker compose up -d --wait
```

Cổng `38100` phục vụ trang hai ngân hàng. Cổng `38040` phục vụ NHNN. Giới hạn hai cổng này cho IP máy trình diễn. Cổng adapter `38101` chỉ cho IP riêng của EC2 app.

## 3. Kiểm tra chuyển tiền

```bash
python3 test-transfer.py http://<IP-public-EC2-demo>:38100
curl -fsS http://127.0.0.1:38040/api/overview
```

Lệnh thử chuyển 150.000 VND và ghi một giao dịch thật trong dữ liệu mô phỏng. Đối chiếu ID giao dịch đã gửi trước khi chạy lại nếu mất kết nối trong lúc kiểm tra.
