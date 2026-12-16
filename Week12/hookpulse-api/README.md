# HookPulse API — Webhook Delivery & HMAC-SHA256 Signing MVP

**HookPulse API** là dịch vụ quản lý và phát sinh webhook cho các đội ngũ B2B SaaS: ký chữ ký số `HMAC-SHA256` thật (`X-HookPulse-Signature`), lưu lịch sử delivery vào SQLite (`pending`, `delivered`, `failed`, `dlq`), giới hạn tốc độ theo API key (`Flask-Limiter`), và tự động ghi nhận request analytics cho admin dashboard.

---

## 1. Cài đặt & chạy trên Windows PowerShell

```powershell
cd "Week12\hookpulse-api"
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt

# Khởi động Flask server tại http://127.0.0.1:5000
python app.py
```

Chạy toàn bộ bộ test tự động (12 test cases dùng SQLite tạm `tmp_path`):

```powershell
.\.venv\Scripts\pytest.exe -v
```

> **Demo API Keys** (tự động seed khi khởi tạo SQLite):
> - User key (`free` tier, `10 req/min`): `hp_live_demo_user_key`
> - Admin key (`scale` tier, `is_admin=True`): `hp_admin_demo_key`

---

## 2. Ví dụ `curl.exe` & Expected Responses

### a) Tạo webhook event có chữ ký HMAC-SHA256 (`POST /api/v1/events`)

```powershell
curl.exe -i -X POST http://127.0.0.1:5000/api/v1/events `
  -H "Content-Type: application/json" `
  -H "X-API-Key: hp_live_demo_user_key" `
  -d '{\"event_type\":\"invoice.paid\",\"target_url\":\"https://hooks.example.com/billing\",\"payload\":{\"invoice_id\":\"inv_1001\",\"amount\":2900}}'
```

**Expected response (`201 Created`):**

```http
HTTP/1.1 201 CREATED
X-HookPulse-Signature: sha256=8f1e...
X-RateLimit-Limit: 10
X-RateLimit-Remaining: 9
X-RateLimit-Reset: 1797396060
```

```json
{
  "attempts": 1,
  "created_at": "2026-12-16T04:36:00+00:00",
  "customer_id": "cust_demo_001",
  "event_type": "invoice.paid",
  "id": "c7a9d3b0-...",
  "payload": {"amount": 2900, "invoice_id": "inv_1001"},
  "signature_hmac": "sha256=8f1e...",
  "status": "delivered",
  "target_url": "https://hooks.example.com/billing"
}
```

### b) Lấy danh sách events kèm filter (`GET /api/v1/events`)

```powershell
curl.exe -s "http://127.0.0.1:5000/api/v1/events?status=delivered&limit=10&offset=0" -H "X-API-Key: hp_live_demo_user_key"
```

**Expected response (`200 OK`):** `{"items": [...], "total": 1, "limit": 10, "offset": 0}`

### c) Xem chi tiết 1 event (`GET /api/v1/events/<event_id>`)

```powershell
curl.exe -s "http://127.0.0.1:5000/api/v1/events/<event_id>" -H "X-API-Key: hp_live_demo_user_key"
```

### d) Kiểm tra lỗi xác thực (`401 Unauthorized`)

```powershell
curl.exe -i http://127.0.0.1:5000/api/v1/events -H "X-API-Key: wrong_key"
```

**Expected response (`401 Unauthorized`):**

```json
{
  "error": {
    "code": "unauthorized",
    "doc_url": "https://docs.hookpulse.io/authentication",
    "message": "Missing or invalid X-API-Key header. Provide a valid API key in the X-API-Key request header."
  }
}
```

### e) Xem Admin Analytics Metrics (`GET /api/v1/admin/metrics`)

```powershell
curl.exe -s http://127.0.0.1:5000/api/v1/admin/metrics -H "X-API-Key: hp_admin_demo_key"
```

**Expected response (`200 OK`):**

```json
{
  "api_mau_30d": 1,
  "avg_latency_ms": 4.21,
  "by_endpoint": [{"avg_latency_ms": 5.1, "calls": 1, "endpoint": "/api/v1/events", "errors": 0}],
  "error_4xx_rate": 0.3333,
  "error_5xx_rate": 0.0,
  "p95_latency_ms": 6.45,
  "today_calls": 3,
  "total_calls": 3
}
```

### f) Bảng giá công khai (`GET /api/v1/pricing`)

```powershell
curl.exe -i http://127.0.0.1:5000/api/v1/pricing
```

Trả về 3 tier (`Free`, `Pro`, `Scale`) kèm header `X-Pricing-Version: 2026-12-16` và `Cache-Control: public, max-age=60`.

---

## 3. Tài liệu Business Plan

Xem bản kế hoạch kinh doanh đầy đủ tại [`docs/business_plan.pdf`](docs/business_plan.pdf) (nguồn HTML: [`docs/business_plan.html`](docs/business_plan.html)).
