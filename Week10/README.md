# SOA - Buổi 10: Service Operation (Change Strategy, Security, Monitoring)

Thư mục này chứa trọn bộ 3 bài tập thực hành Buổi 10, được tổ chức tách biệt thành 3 thư mục độc lập để thuận tiện chạy thử, nộp lên LMS và đẩy lên GitHub:

```text
Week10/
├── README.md
├── bai1_cicd/                         # Bài 1: Multi-stage Dockerfile + GitHub Actions CI/CD
│   ├── .github/workflows/ci.yml
│   ├── .dockerignore
│   ├── Dockerfile
│   ├── app.py
│   ├── requirements.txt
│   └── tests/test_app.py
├── bai2_security/                     # Bài 2: 4-Layer Security (nâng cấp từ Week6 Social Network API)
│   ├── .dockerignore
│   ├── .env.example
│   ├── .gitignore
│   ├── Dockerfile
│   ├── app.py
│   ├── docker-compose.yml
│   ├── models.py
│   ├── requirements.txt
│   ├── schemas.py
│   ├── verify_security.ps1
│   ├── verify_security.sh
│   └── verify_security_output.log     # Log chứng minh curl -i đã verify
└── bai3_monitoring/                   # Bài 3: Prometheus + Grafana RED Dashboard + Alert Rules
    ├── Dockerfile
    ├── app.py
    ├── docker-compose.yml
    ├── load_gen.py
    ├── prometheus.yml
    ├── requirements.txt
    ├── rules/alert.yml
    ├── grafana/
    │   ├── dashboards/red_dashboard.json
    │   └── provisioning/
    │       ├── dashboards/dashboards.yml
    │       └── datasources/prometheus.yml
    ├── grafana_red_dashboard.png      # Ảnh PNG xuất từ Grafana Dashboard (4 panel RED)
    └── prometheus_alerts_snapshot.json
```

---

## BÀI 1: Dockerfile Production + GitHub Actions CI/CD (`bai1_cicd/`)

### Điểm nổi bật
- Flask API có `GET /healthz` (`200 OK`, `{"status": "ok"}`), `GET /readyz`, và CRUD `/api/items` kèm `pytest` (`tests/test_app.py`).
- **Multi-stage `Dockerfile`** dùng `python:3.12-slim`:
  - Stage `builder`: cài dependencies (gồm `gunicorn`) vào `/opt/venv`.
  - Stage `runtime`: copy `/opt/venv` + `app.py`, chạy bằng non-root `USER 65532:65532`, `EXPOSE 8000`, `CMD ["gunicorn", "-b", "0.0.0.0:8000", "app:app"]`.
- **GitHub Actions (`.github/workflows/ci.yml`)**:
  - Trigger `push` vào `main` và `pull_request`, `permissions: contents: read, packages: write`.
  - Job `test`: Python 3.12 + `pytest -q`.
  - Job `publish` (`needs: test`, chỉ chạy khi push vào `main`): login `ghcr.io` bằng `GITHUB_TOKEN`, build & push image gắn tag `${{ github.sha }}` (và `latest`).
  - Job `deploy` (tùy chọn): chỉ chạy khi bật `vars.ENABLE_DEPLOY == 'true'` nên CI vẫn pass xanh 100% khi chưa gắn VM thật.
  - *Lưu ý khi đẩy lên repo GitHub monorepo*: copy `.github/workflows/ci.yml` ra thư mục gốc repo (và thêm `working-directory: Week10/bai1_cicd` + `context: Week10/bai1_cicd`) hoặc đẩy thư mục `bai1_cicd/` thành repo độc lập.

### Lệnh chạy & kiểm chứng (PowerShell)
```powershell
cd Week10\bai1_cicd
..\..\.venv\Scripts\python.exe -m pytest -q
docker build -t soa-week10-bai1:local .
docker run -d --name bai1_test -p 8000:8000 soa-week10-bai1:local
docker exec bai1_test id
curl.exe -i http://localhost:8000/healthz
curl.exe -i http://localhost:8000/readyz
docker rm -f bai1_test
```

### Kết quả đã verify
- `pytest -q`: **5 passed**.
- Container chạy với non-root **`uid=65532 gid=65532`**.
- `GET /healthz` -> `HTTP/1.1 200 OK` `{"status":"ok"}`.
- `GET /readyz` -> `HTTP/1.1 200 OK` `{"status":"ready"}`.

---

## BÀI 2: Nâng cấp bảo mật 4 lớp cho API Buổi 6 (`bai2_security/`)

Dựa trên đặc tả **Social Network API (Auth + Posts)** trong `Week6/openapi.yaml` và `Week6/SecurityAudit.md`, bổ sung đủ CRUD (`/auth/login`, `/auth/refresh`, `/auth/logout`, `/posts`, `/posts/<id>`) cùng **4 lớp bảo vệ**:
1. **Lớp 1 – Secrets & Hardening:** Đọc `JWT_SECRET`, `DATABASE_URL`, `REDIS_URL`, `FORCE_HTTPS` từ env (`.env.example`, `.env` nằm trong `.gitignore`); `app.config["DEBUG"] = False`; global error handler không leak stack trace.
2. **Lớp 2 – Security Headers (`flask-talisman`):** `Strict-Transport-Security`, `Content-Security-Policy: default-src 'none'`, `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Cache-Control: no-store` cho endpoint `/auth/*` và `/posts*`. `FORCE_HTTPS` mặc định `True` cho prod, đặt `False` trong `docker-compose.yml` để test HTTP local bằng `curl -i`.
3. **Lớp 3 – Rate Limiting (`flask-limiter` + Redis):** `client_key()` phân biệt `u:<sub>` (JWT hợp lệ) và `ip:<addr>`; `headers_enabled=True` trả `X-RateLimit-*` và `Retry-After`; `/auth/login` giới hạn `5/minute; 20/hour` theo IP; protected CRUD giới hạn `10/minute`; custom handler `429` JSON rõ ràng.
4. **Lớp 4 – JWT Auth & Input Validation:** Decorator `@jwt_required` verify `HS256`, bắt buộc `sub` & `exp`, kiểm tra `type` (`access`/`refresh`) và revocation (`jti`); đúng thứ tự `@limiter.limit(...)` -> `@jwt_required` -> handler; validate input bằng `pydantic` trả `400`; toàn bộ DB query dùng SQLAlchemy ORM; chống BOLA trả `404` khi đọc bài private của user khác.

### Tài khoản demo được seed sẵn
- `an@vnu.edu.vn` / `Password123!`
- `binh@vnu.edu.vn` / `Password123!`

### Lệnh chạy & kiểm chứng (PowerShell)
```powershell
cd Week10\bai2_security
docker compose up -d --build
.\verify_security.ps1
# Dừng stack khi test xong:
docker compose down
```

### Kết quả đã verify (lưu tại `bai2_security/verify_security_output.log`)
- Security headers đầy đủ (`Strict-Transport-Security`, `Content-Security-Policy: default-src 'none'`, `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Cache-Control: no-store`).
- `401 Unauthorized` cho cả 3 trường hợp: thiếu token, sai token, token hết hạn.
- `400 Bad Request` khi gửi payload sai schema/kiểu dữ liệu/extra field.
- `201 Created` & `200 OK` khi token hợp lệ + payload hợp lệ; `404 Not Found` khi kiểm thử chống BOLA (`GET /posts/3`).
- `429 Too Many Requests` kèm `X-RateLimit-Limit`, `X-RateLimit-Remaining: 0`, `Retry-After` cho cả `/posts` (`10/min`) và `/auth/login` (`5/min`).

---

## BÀI 3: Monitoring với Prometheus + Grafana (`bai3_monitoring/`)

### Kiến trúc
- **`app`** (`localhost:8000`): Flask API tích hợp `prometheus_flask_exporter` (`PrometheusMetrics(app)`), chạy Gunicorn `-w 1 --threads 4` để số liệu metric nhất quán, expose `/metrics`.
- **`prometheus`** (`localhost:9090`): scrape `app:8000/metrics` mỗi `10s`, nạp alert rules từ `rules/alert.yml`:
  - `ApiP95High`: p95 latency > `1s` trong `1m` (`warning`).
  - `ApiHigh5xxRate`: tỉ lệ 5xx > `5%` trong `1m` (`critical`).
- **`grafana`** (`localhost:3000`, anonymous Viewer hoặc `admin`/`admin`): auto-provision sẵn datasource Prometheus và Dashboard RED Method 4 panel (`grafana/dashboards/red_dashboard.json`):
  1. **Rate**: `sum(rate(flask_http_request_total[1m]))`
  2. **Errors**: tỉ lệ 5xx `%`
  3. **Duration (p95 & p50)**: `histogram_quantile(0.95, sum by (le) (rate(flask_http_request_duration_seconds_bucket[5m])))`
  4. **Requests by Status Code**: phân bố `200 / 400 / 500`

### Lệnh chạy & kiểm chứng (PowerShell)
```powershell
cd Week10\bai3_monitoring
docker compose up -d --build
# Sinh traffic hỗn hợp trong 85 giây để kích hoạt alert và vẽ dashboard:
..\..\.venv\Scripts\python.exe load_gen.py --duration 85 --workers 4
# Kiểm tra targets & alerts:
curl.exe -s http://localhost:9090/api/v1/targets
curl.exe -s http://localhost:9090/api/v1/alerts
# Mở Grafana Dashboard: http://localhost:3000
# Dừng stack khi không dùng:
docker compose down
```

### Kết quả đã verify
- `/metrics` expose đầy đủ `flask_http_request_duration_seconds_*` và `flask_http_request_total`.
- Prometheus target `app:8000`: **`UP`**.
- `load_gen.py` gửi **896 requests** (`200: 677`, `400: 120`, `500: 99`).
- Cả 2 Alert Rules chuyển sang **`FIRING`**:
  - `ApiP95High`: `p95 = 2.078s` (> 1s)
  - `ApiHigh5xxRate`: `5xx = 11.12%` (> 5%)
- Ảnh dashboard đã xuất và lưu tại **`bai3_monitoring/grafana_red_dashboard.png`**.

---

## Danh sách file nộp lên LMS
1. **Bài 1:** `Week10/bai1_cicd/` (`app.py`, `requirements.txt`, `Dockerfile`, `.dockerignore`, `tests/test_app.py`, `.github/workflows/ci.yml`).
2. **Bài 2:** `Week10/bai2_security/` (`app.py`, `models.py`, `schemas.py`, `requirements.txt`, `Dockerfile`, `docker-compose.yml`, `.env.example`, `.gitignore`, `verify_security.ps1`, `verify_security.sh`, `verify_security_output.log`).
3. **Bài 3:** `Week10/bai3_monitoring/` (`app.py`, `requirements.txt`, `Dockerfile`, `docker-compose.yml`, `prometheus.yml`, `rules/alert.yml`, `grafana/...`, `load_gen.py`, `grafana_red_dashboard.png`, `prometheus_alerts_snapshot.json`).
4. **Tổng hợp:** `Week10/README.md`.
