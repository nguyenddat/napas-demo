# Ngân hàng Nhà nước mô phỏng

Thư mục này dành cho hệ thống NHNN mô phỏng, độc lập với NAPAS và [ngân hàng thành viên](../src_bank/README.md).

**Đã triển khai:** giao diện NHNN mô phỏng chạy tại `http://127.0.0.1:38040/` bằng Compose riêng của thư mục này, mở trực tiếp không cần phiên ứng dụng.
Tab **Sổ theo kỳ** liệt kê các kỳ, số dư ngân hàng và kết quả đối soát tổng. Tab **Chi tiết kỳ** hiển thị các khoản phải trả,
phải thu ròng hoặc bút toán đã quyết toán của kỳ được chọn. Proxy của demo chỉ đọc `GET /v1/nhnn/overview` từ
[service settlement](../../docs/services/settlement/handbook/README.md) qua mạng Docker nội bộ `napas-nhnn-demo`.
Settlement vẫn thực hiện bù trừ và quyết toán trên sổ mô phỏng.

Chạy từ gốc repository sau khi Compose NAPAS đã khởi động Settlement:

```powershell
docker compose -f demo/src_NHNN/compose.yaml up -d --build --wait
curl.exe http://127.0.0.1:38040/api/overview
```

Forward cổng `38040` nếu cần mở từ máy khác.

**Dự kiến:** NAPAS tính nghĩa vụ ròng và gửi kết quả bù trừ theo kỳ. NHNN mô phỏng quản lý tài khoản quyết toán của các ngân hàng, kiểm tra nguồn, ghi sổ và trả kết quả cho NAPAS. Hai hệ thống trao đổi qua API và quản lý dữ liệu riêng.
