# Tài liệu Đặc tả REST API - CloudVault

Tài liệu chi tiết về các điểm cuối (Endpoints), định dạng dữ liệu (Payload), mã trạng thái và trạng thái triển khai thực tế của hệ thống CloudVault.

---

## Quy ước chung

- **Base URL qua Nginx (khuyên dùng):** `http://localhost/api` *(FastAPI nội bộ không có tiền tố `/v1`; nếu gọi trực tiếp cổng Backend thì dùng `http://localhost:8000`)*.
- **Xác thực:** Bearer Token (JWT) gửi qua header `Authorization: Bearer <access_token>`.
- **Đơn vị dung lượng:** Thống nhất dùng `bytes` trên toàn bộ API (`1 GB = 1024^3 = 1073741824 bytes`).
- **Định dạng thời gian:** ISO 8601 UTC (ví dụ `2026-12-24T00:00:00`).
- **Định dạng ID & Key thực tế:**
  - User ID: `usr_<12 hex>` (ví dụ `usr_5300e1295492`)
  - File / Folder ID: `fil_<12 hex>`
  - Subscription ID: `sub_<12 hex>`
  - Plan ID: `free`, `basic`, `pro`
  - Bucket S3 dùng chung: `cloudvault-data`
  - Object Key: `user_<user_id>/<file_id>_<filename>` (ví dụ `user_usr_5300e1295492/fil_1234567890ab_report.pdf`)
- **Định dạng lỗi chuẩn:**
  ```json
  {
    "detail": "Thông báo lỗi mô tả nguyên nhân",
    "code": "OPTIONAL_ERROR_CODE"
  }
  ```
- **Ý nghĩa các mã trạng thái HTTP:**
  - `401 Unauthorized`: Thiếu token, token sai chữ ký, đã hết hạn hoặc tài khoản không ở trạng thái `active`.
  - `403 Forbidden`: Không đủ quyền (ví dụ user thường gọi API Admin) hoặc vượt quá hạn mức dung lượng cho phép.
  - `404 Not Found`: Tài nguyên không tồn tại **hoặc** không thuộc quyền sở hữu của bạn (ẩn sự tồn tại để đảm bảo cô lập tenant).
  - `409 Conflict`: Xung đột trạng thái nghiệp vụ (ví dụ: file chưa hoàn tất upload, đã xác nhận trước đó, đang ở sẵn gói muốn đổi hoặc không thể hạ cấp).
  - `422 Unprocessable Entity`: Dữ liệu đầu vào sai định dạng theo schema Pydantic.
- **Quy ước trạng thái (lowercase):** `role` (`user` / `admin`), `user.status` (`active` / `suspended`), `file.status` (`pending` / `completed`), `subscription.status` (`active` / `cancelled` / `expired`), `invoice.status` (`unpaid` / `paid` / `overdue` — *lưu ý: model `Invoice` hiện tại đang đặt giá trị mặc định `"UNPAID"` viết hoa, sẽ thống nhất khi triển khai module Billing*).

---

## 1. Authentication & Users (`/auth`)

### 1.1. Đăng ký tài khoản — `[Đã có]`
- **Endpoint:** `POST /auth/register`
- **Request Body:**
```json
{
  "email": "user@example.com",
  "password": "StrongPassword123!",
  "full_name": "Nguyen Van A"
}
```
- **Response 201 Created:**
```json
{
  "message": "Đăng ký tài khoản thành công!",
  "user": {
    "id": "usr_5300e1295492",
    "email": "user@example.com",
    "full_name": "Nguyen Van A",
    "role": "user",
    "status": "active",
    "storage_prefix": "user_usr_5300e1295492/",
    "created_at": "2026-12-24T00:00:00",
    "current_plan": "Free"
  }
}
```
- **Lỗi:** `400` nếu email đã tồn tại.

### 1.2. Đăng nhập — `[Đã có]`
- **Endpoint:** `POST /auth/login`
- **Request Body:**
```json
{
  "email": "user@example.com",
  "password": "StrongPassword123!"
}
```
- **Response 200 OK:**
```json
{
  "access_token": "eyJhbGciOiJIUzI1NiIsIn...",
  "token_type": "bearer"
}
```
- **Lỗi:** `401` sai email/mật khẩu; `403` tài khoản không ở trạng thái `active`.

### 1.3. Lấy thông tin tài khoản hiện tại — `[Đã có]`
- **Endpoint:** `GET /auth/me`
- **Headers:** `Authorization: Bearer <token>`
- **Response 200 OK:**
```json
{
  "id": "usr_5300e1295492",
  "email": "user@example.com",
  "full_name": "Nguyen Van A",
  "role": "user",
  "status": "active",
  "storage_prefix": "user_usr_5300e1295492/",
  "created_at": "2026-12-24T00:00:00"
}
```
> *Ghi chú: API `/auth/me` không trả về thông tin dung lượng; vui lòng gọi `GET /usage` để xem dung lượng đã dùng và hạn mức gói.*

---

## 2. Quản lý Tệp và Thư mục (`/files`, `/folders`)

### Luồng Upload chuẩn (Presigned PUT URL)
1. Frontend gọi `POST /files/upload-url` kèm `name`, `size`, `content_type`, `parent_id` → nhận `upload_url` và `file_id` (lúc này bản ghi DB có `status = "pending"`).
2. Frontend thực hiện HTTP `PUT` đẩy nội dung tệp trực tiếp lên `upload_url` (đi qua Nginx tới bucket `cloudvault-data`). **Bắt buộc** gửi đúng header `Content-Type` khớp với `content_type` đã khai báo ở bước 1.
3. Ngay khi `PUT` thành công (`200 OK`), Frontend **tự động** gọi `POST /files/{file_id}/confirm` (không cần thao tác thêm từ người dùng) để Backend kiểm tra dung lượng thực tế trên MinIO và chốt `status = "completed"`.
4. Nếu bước `PUT` thất bại hoặc bị người dùng hủy giữa chừng, Frontend **không** gọi `confirm` (bản ghi `pending` chỉ tạm giữ chỗ tối đa 1 giờ rồi tự hết hiệu lực tính quota và không hiển thị trong `GET /files`).

### 2.1. Lấy danh sách tệp & thư mục — `[Đã có]`
- **Endpoint:** `GET /files`
- **Lưu ý thực tế:** Chỉ trả về các mục có `status = "completed"` và `deleted_at IS NULL`; trường `size` trả về dung lượng thực tế (`actual_size` nếu có, fallback `size`).
- **Query Params:**
  - `parent_id` (optional): ID thư mục cha (mặc định `null` = root)
  - `page` (int, mặc định `1`)
  - `limit` (int, mặc định `50`, tối đa `100`)
  - `sort_by` (`name` | `size` | `created_at`, mặc định `created_at`)
  - `order` (`asc` | `desc`, mặc định `desc`)
  - `search` (optional string): tìm kiếm theo tên tệp
- **Response 200 OK:**
```json
{
  "items": [
    {
      "id": "fil_884920a1b2c3",
      "name": "BaoCaoCuoiKy.pdf",
      "is_folder": false,
      "size": 1548290,
      "content_type": "application/pdf",
      "created_at": "2026-12-24T00:00:00"
    }
  ],
  "total": 1,
  "page": 1,
  "limit": 50
}
```

### 2.2. Yêu cầu Presigned URL để Upload — `[Đã có]`
- **Endpoint:** `POST /files/upload-url`
- **Request Body:**
```json
{
  "name": "report.pdf",
  "size": 1048576,
  "content_type": "application/pdf",
  "parent_id": null
}
```
- **Response 200 OK:**
```json
{
  "upload_url": "http://localhost/cloudvault-data/user_usr_5300e1295492/fil_884920a1b2c3_report.pdf?X-Amz-Algorithm=...",
  "file_id": "fil_884920a1b2c3",
  "object_key": "user_usr_5300e1295492/fil_884920a1b2c3_report.pdf",
  "expires_in": 900
}
```
- **Lỗi:**
  - `403 Forbidden`: Vượt giới hạn tối đa (`max_bytes`) của gói hiện tại.
  - `404 Not Found`: `parent_id` không tồn tại hoặc không phải thư mục thuộc sở hữu của bạn.
- **Lưu ý (giới hạn đã biết):** `POST /files/upload-url` hiện chưa chặn trùng tên tệp khi upload (kiểm tra trùng tên `409 NAME_EXISTS` được áp dụng khi tạo thư mục `POST /folders` và đổi tên `PATCH /files/{file_id}`).

### 2.3. Xác nhận Upload hoàn tất — `[Đã có]`
- **Endpoint:** `POST /files/{file_id}/confirm`
- **Response 200 OK:** (Idempotent: gọi lại nhiều lần trên tệp đã `completed` vẫn trả `200 OK`)
```json
{
  "message": "Tệp đã được xác nhận thành công.",
  "file_id": "fil_884920a1b2c3",
  "size": 1048576,
  "status": "completed"
}
```
- **Lỗi:**
  - `404 Not Found`: Tệp không tồn tại hoặc không thuộc sở hữu của bạn.
  - `409 Conflict`: Tệp chưa được tải lên MinIO (chưa hoàn tất bước `PUT`).
  - `403 Forbidden`: Dung lượng thực tế trên MinIO vượt quá giới hạn tối đa của gói (tệp trên MinIO và bản ghi DB sẽ bị xóa ngay lập tức).

### 2.4. Yêu cầu Presigned URL để Download — `[Đã có]`
- **Endpoint:** `GET /files/{file_id}/download-url`
- **Response 200 OK:**
```json
{
  "download_url": "http://localhost/cloudvault-data/user_usr_5300e1295492/fil_884920a1b2c3_report.pdf?X-Amz-Algorithm=...",
  "expires_in": 900
}
```
- **Lỗi:**
  - `404 Not Found`: Tệp không tồn tại, là thư mục, hoặc không thuộc sở hữu của bạn.
  - `409 Conflict`: Tệp đang ở trạng thái `pending`, chưa xác nhận hoàn tất upload.

### 2.5. Tạo thư mục mới — `[Đã có]`
- **Endpoint:** `POST /folders`
- **Quy tắc tên:** Bỏ khoảng trắng hai đầu, dài `1–255` ký tự, không chứa `/` hoặc `\`, không phải `.` hoặc `..`. Tên là duy nhất (không phân biệt hoa/thường) trong cùng thư mục cha (file và thư mục dùng chung namespace).
- **Request Body:**
```json
{
  "name": "DoAnTotNghiep",
  "parent_id": null
}
```
- **Response 201 Created:**
```json
{
  "id": "fil_110293a1b2c3",
  "name": "DoAnTotNghiep",
  "parent_id": null,
  "is_folder": true,
  "size": 0,
  "created_at": "2026-12-31T00:00:00"
}
```
- **Lỗi:**
  - `422 Unprocessable Entity`: Tên không hợp lệ.
  - `404 Not Found`: `parent_id` không tồn tại, đã bị xóa hoặc không thuộc sở hữu của bạn.
  - `409 Conflict` (`code: "NAME_EXISTS"`): Đã có tệp/thư mục trùng tên trong cùng thư mục cha.

### 2.6. Đổi tên tệp hoặc thư mục — `[Đã có]`
- **Endpoint:** `PATCH /files/{file_id}`
- **Lưu ý:** Chỉ cập nhật tên (`name`), không thay đổi `object_key`, `size`, `status` hoặc `parent_id`. File đang `pending` chưa confirm không thể đổi tên (`404`).
- **Request Body:**
```json
{
  "name": "Documents"
}
```
- **Response 200 OK:**
```json
{
  "id": "fil_110293a1b2c3",
  "name": "Documents",
  "is_folder": true,
  "parent_id": null
}
```
- **Lỗi:**
  - `422 Unprocessable Entity`: Tên không hợp lệ.
  - `404 Not Found`: Không tìm thấy, đã bị xóa, không thuộc sở hữu của bạn, hoặc là file đang `pending`.
  - `409 Conflict` (`code: "NAME_EXISTS"`): Đã có tệp/thư mục khác trùng tên trong cùng thư mục cha (đổi sang chính tên hiện tại hoặc chỉ đổi hoa/thường vẫn thành công `200`).

### 2.7. Xóa mềm tệp hoặc thư mục (đệ quy) — `[Đã có]`
- **Endpoint:** `DELETE /files/{file_id}`
- **Cơ chế:** Xóa mềm (`deleted_at`) trong một transaction duy nhất. Nếu là thư mục, toàn bộ thư mục con và tệp bên trong (kể cả tệp `pending`) ở mọi độ sâu đều bị đánh dấu `deleted_at` và tự động trừ khỏi dung lượng `GET /usage`. **Lưu ý:** Object thực tế trên MinIO vẫn được giữ nguyên (sẽ được dọn bởi job nền sau này).
- **Response 200 OK:**
```json
{
  "message": "Xóa thành công.",
  "deleted_count": 3
}
```
- **Lỗi:**
  - `404 Not Found`: Không tìm thấy, không thuộc sở hữu của bạn, hoặc đã bị xóa trước đó.
```

---

## 3. Chia sẻ tệp (`/shares`)

### 3.1. Tạo link chia sẻ — `[Dự kiến]`
- **Endpoint:** `POST /shares`
- **Request Body:**
```json
{
  "file_id": "fil_884920a1b2c3",
  "expires_in_hours": 24,
  "password": null
}
```
- **Response 201 Created:**
```json
{
  "share_url": "http://localhost/s/sh_928fka819a",
  "token": "sh_928fka819a",
  "expires_at": "2026-12-25T00:00:00"
}
```

### 3.2. Thu hồi link chia sẻ — `[Dự kiến]`
- **Endpoint:** `DELETE /shares/{share_id}`

### 3.3. Truy cập tệp từ link chia sẻ công khai — `[Dự kiến]`
- **Endpoint:** `GET /s/{token}`
- **Headers:** Không yêu cầu đăng nhập.
- **Response 200 OK:**
```json
{
  "file_name": "BaoCaoCuoiKy.pdf",
  "file_size": 1548290,
  "download_url": "http://localhost/cloudvault-data/...",
  "has_password": false
}
```

---

## 4. Gói cước, Thuê bao & Dung lượng (`/plans`, `/subscription`, `/usage`)

### 4.1. Danh sách các gói cước — `[Đã có]`
- **Endpoint:** `GET /plans` *(Công khai, không cần đăng nhập; chỉ trả về các gói `is_active = true`, sắp xếp theo `quota_gb` tăng dần)*.
- **Response 200 OK:**
```json
[
  {
    "id": "free",
    "name": "Free",
    "quota_gb": 1,
    "max_quota_gb": 1,
    "price_month": 0,
    "price_per_extra_gb": 0,
    "can_overage": false,
    "is_active": true
  },
  {
    "id": "basic",
    "name": "Basic",
    "quota_gb": 20,
    "max_quota_gb": 40,
    "price_month": 50000,
    "price_per_extra_gb": 3000,
    "can_overage": true,
    "is_active": true
  },
  {
    "id": "pro",
    "name": "Pro",
    "quota_gb": 100,
    "max_quota_gb": 200,
    "price_month": 200000,
    "price_per_extra_gb": 3000,
    "can_overage": true,
    "is_active": true
  }
]
```

### 4.2. Xem mức sử dụng hiện tại — `[Đã có]`
- **Endpoint:** `GET /usage`
- **Headers:** `Authorization: Bearer <token>`
- **Response 200 OK:**
```json
{
  "plan_name": "Basic",
  "storage_bytes_used": 1073741824,
  "storage_quota_bytes": 21474836480,
  "storage_max_bytes": 42949672960,
  "storage_overage_bytes": 0,
  "storage_remaining_bytes": 41875931136,
  "percent_used": 5.0,
  "can_overage": true
}
```

### 4.3. Xem gói đăng ký hiện tại — `[Đã có]`
- **Endpoint:** `GET /subscription`
- **Headers:** `Authorization: Bearer <token>`
- **Response 200 OK:**
```json
{
  "plan_id": "free",
  "plan_name": "Free",
  "status": "active",
  "start_date": "2026-12-24T00:00:00"
}
```

### 4.4. Đổi gói dịch vụ (nâng cấp / hạ cấp) — `[Đã có]`
- **Endpoint:** `POST /subscription/change` *(có hiệu lực ngay lập tức)*
- **Headers:** `Authorization: Bearer <token>`
- **Request Body:**
```json
{
  "plan_id": "basic"
}
```
- **Response 200 OK:** Trả về giống `GET /subscription` cho gói mới vừa tạo (`status: "active"`).
- **Lỗi:**
  - `404 Not Found`: `plan_id` không tồn tại hoặc không `active`.
  - `409 Conflict` (`code: "ALREADY_ON_PLAN"`): Người dùng đang ở gói này.
  - `409 Conflict` (`code: "DOWNGRADE_NOT_ALLOWED"`): Dung lượng đang dùng vượt quá `quota_bytes` của gói đích:
    ```json
    {
      "detail": "Không thể hạ cấp xuống gói Free vì dung lượng đang dùng (...) vượt quá hạn mức gói đích (...).",
      "code": "DOWNGRADE_NOT_ALLOWED",
      "used_bytes": 2147483648,
      "target_quota_bytes": 1073741824
    }
    ```

---

## 5. Hóa đơn & Thanh toán Sandbox (`/invoices`, `/payments`)

### 5.1. Danh sách hóa đơn của người dùng — `[Dự kiến]`
- **Endpoint:** `GET /invoices`
- **Response 200 OK:**
```json
[
  {
    "id": "inv_202612_01",
    "period_start": "2026-12-01T00:00:00",
    "period_end": "2026-12-31T23:59:59",
    "amount": 53000,
    "status": "unpaid",
    "due_date": "2027-01-05T00:00:00"
  }
]
```

### 5.2. Chi tiết hóa đơn — `[Dự kiến]`
- **Endpoint:** `GET /invoices/{id}`
- **Quy tắc tính:** `tổng = phí gói + phí vượt` (gồm tối đa 2 loại dòng trong `items[]`: phí gói cố định và phí vượt dung lượng).
- **Response 200 OK:**
```json
{
  "id": "inv_202612_01",
  "period_start": "2026-12-01T00:00:00",
  "period_end": "2026-12-31T23:59:59",
  "amount": 53000,
  "status": "unpaid",
  "due_date": "2027-01-05T00:00:00",
  "items": [
    {
      "description": "Phí gói Basic tháng 12/2026",
      "quantity": 1,
      "unit_price": 50000,
      "amount": 50000
    },
    {
      "description": "Phí vượt dung lượng trung bình (1 GB)",
      "quantity": 1,
      "unit_price": 3000,
      "amount": 3000
    }
  ]
}
```

### 5.3. Khởi tạo thanh toán hóa đơn — `[Dự kiến]`
- **Endpoint:** `POST /invoices/{id}/pay`
- **Request Body:**
```json
{
  "provider": "vnpay_sandbox"
}
```
- **Response 200 OK:** Trả về đường dẫn chuyển hướng sang cổng thanh toán sandbox:
```json
{
  "payment_url": "https://sandbox.vnpayment.vn/paymentv2/vpcpay.html?..."
}
```

### 5.4. Callback / Webhook nhận kết quả thanh toán — `[Dự kiến]`
- **Endpoint:** `POST /payments/callback`
- **Xử lý:** Xác thực checksum từ cổng thanh toán, cập nhật trạng thái hóa đơn sang `paid`. *(Lưu ý: Định dạng payload callback cụ thể phụ thuộc vào cổng thanh toán được chọn và sẽ do người phụ trách Billing chốt lại).*

---

## 6. API Quản trị viên (`/admin`)

> Tất cả endpoint bên dưới (kể cả `GET /admin/ping`) đều được bảo vệ ở cấp router bằng `require_admin` (`401` nếu thiếu/lỗi token, `403` nếu là `user` thường).

### 6.0. Kiểm tra kết nối Admin — `[Đã có]`
- **Endpoint:** `GET /admin/ping`
- **Response 200 OK:** `{"module": "admin", "status": "ready"}`

### 6.1. Danh sách & tìm kiếm người dùng — `[Đã có]`
- **Endpoint:** `GET /admin/users`
- **Query Params:** `page` (`>= 1`, mặc định `1`), `limit` (`1..100`, mặc định `20`), `search` (tìm không phân biệt hoa/thường theo `email` hoặc `full_name`).
- **Response 200 OK:**
```json
{
  "items": [
    {
      "id": "usr_5300e1295492",
      "email": "free@test.com",
      "full_name": "Free User",
      "role": "user",
      "status": "active",
      "created_at": "2026-12-30T00:00:00",
      "plan_name": "Free",
      "storage_bytes_used": 0
    }
  ],
  "total": 1,
  "page": 1,
  "limit": 20
}
```
- **Lỗi:** `401`, `403`, `422` (tham số `page`/`limit` ngoài giới hạn).

### 6.2. Khóa / mở khóa hoặc đổi vai trò người dùng — `[Đã có]`
- **Endpoint:** `PATCH /admin/users/{user_id}`
- **Request Body:** Ít nhất 1 trường (`status`: `"active" | "suspended"`, `role`: `"user" | "admin"`).
```json
{
  "status": "suspended"
}
```
- **Response 200 OK:** Trả về `AdminUserOut` (cùng cấu trúc item trong `GET /admin/users`).
- **Lỗi:**
  - `400 Bad Request` (`code: "SELF_MODIFICATION_NOT_ALLOWED"`): Admin tự thay đổi `status` hoặc `role` của chính mình.
  - `400 Bad Request` (`code: "LAST_ADMIN"`): Khóa hoặc hạ quyền admin `active` cuối cùng.
  - `404 Not Found`: Không tìm thấy người dùng.
  - `422 Unprocessable Entity`: Body rỗng hoặc giá trị `status`/`role` không hợp lệ.

### 6.3. Thống kê tổng quan hệ thống — `[Đã có]`
- **Endpoint:** `GET /admin/stats`
- **Response 200 OK:**
  - `total_storage_bytes` & `total_files`: chỉ tính tệp `status = "completed"`, `is_folder = false`, `deleted_at IS NULL` (dùng `coalesce(actual_size, size)`).
  - `expected_monthly_revenue`: tổng phí tháng (`price_month`) của các subscription đang `active` (chưa gồm phí vượt mức).
```json
{
  "total_users": 7,
  "active_users": 6,
  "total_files": 1,
  "total_storage_bytes": 1020054732,
  "total_revenue": 0.0,
  "expected_monthly_revenue": 250000,
  "users_by_plan": {
    "Free": 5,
    "Basic": 1,
    "Pro": 1
  }
}
```

### 6.4. Quản lý gói dịch vụ (`/admin/plans`) — `[Đã có]`
> **Quy tắc nghiệp vụ:**
> - `price_per_extra_gb = 0` nghĩa là gói **không cho phép vượt quota** (`can_overage = false`).
> - Gói `free` được bảo vệ (`PLAN_PROTECTED`): không thể vô hiệu hóa/xóa, và `price_month`, `price_per_extra_gb` bắt buộc giữ `0` (chỉ có thể chỉnh `quota_gb` hoặc `name`).
> - Vô hiệu hóa một gói (`is_active = false` hoặc `DELETE` khi đang có subscription) chỉ ẩn gói khỏi `GET /plans` và chặn đăng ký mới ở `POST /subscription/change`; người dùng đang đăng ký gói đó vẫn giữ nguyên hạn mức hiện tại.

- **`GET /admin/plans`** — Trả về tất cả gói (kể cả `is_active = false`), kèm `max_quota_gb`, `can_overage`, `active_subscribers` (giá tiền dạng số nguyên VND, không trả `price_per_egress_gb`).
- **`POST /admin/plans`** — Tạo gói mới (`201 Created`): `id` (`1–50` ký tự), `name` (`1–50` ký tự, duy nhất không phân biệt hoa/thường), `quota_gb` (`1–100000`), `price_month` (`>= 0`), `price_per_extra_gb` (`>= 0`), `is_active` (`true`).
  - Lỗi: `400` trùng `id`, `409` (`code: "NAME_EXISTS"`) trùng tên, `422` sai validation.
- **`PATCH /admin/plans/{plan_id}`** — Cập nhật gói (`200 OK`; không thể đổi `id`).
  - Lỗi: `400` (`code: "PLAN_PROTECTED"`) khi sửa giá hoặc tắt gói `free`, `404` không tìm thấy, `409` (`code: "NAME_EXISTS"`), `422` sai validation.
- **`DELETE /admin/plans/{plan_id}`** — Nếu có subscription tham chiếu thì chuyển `is_active = false` (`action: "deactivated"`); ngược lại xóa khỏi DB (`action: "deleted"`).
  - Lỗi: `400` (`code: "PLAN_PROTECTED"`) với gói `free`, `404` không tìm thấy.

### 6.5. Đổi trạng thái hóa đơn thủ công (R6) — `[Dự kiến]`
- **Endpoint dự kiến:** `PATCH /admin/invoices/{invoice_id}` (chờ module Billing hoàn thiện).

---

## 7. Tài khoản test (chỉ dùng khi dev)

> ⚠️ **Cảnh báo bảo mật:** Các tài khoản dưới đây chỉ được tạo khi `SEED_MOCK_DATA=true`. **Trên môi trường EC2 / production, BẮT BUỘC đặt `SEED_MOCK_DATA=false`** và thiết lập `ADMIN_PASSWORD` riêng.

Mật khẩu mặc định khi dev được cấu hình qua `SEED_MOCK_PASSWORD` (mặc định `abc123`).

| Email | Role | Gói | Trạng thái | Mục đích kiểm thử |
| --- | --- | --- | --- | --- |
| `admin@cloudvault.com` | `admin` | Free | `active` | Quản trị viên (`/admin/*`) |
| `free@test.com` | `user` | Free | `active` | User gói Free thông thường |
| `free2@test.com` | `user` | Free | `active` | Kiểm tra cô lập dữ liệu (tenant isolation) |
| `basic@test.com` | `user` | Basic | `active` | Kiểm tra gói trả phí 20 GB (cap 40 GB) |
| `pro@test.com` | `user` | Pro | `active` | Kiểm tra gói trả phí 100 GB (cap 200 GB) |
| `nearfull@test.com` | `user` | Free | `active` | Đã dùng sẵn ~0.95 GB (`fake-large-file.bin` giả lập quota, tải xuống sẽ lỗi) |
| `locked@test.com` | `user` | Free | `suspended` | Kiểm tra từ chối đăng nhập/token tài khoản bị khóa |
