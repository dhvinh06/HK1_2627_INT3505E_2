# Phân tích kiến trúc: GitHub REST API (v3)

- **Đối tượng phân tích:** GitHub REST API (v3)
- **Base URL:** https://api.github.com
- **Kiểu kiến trúc:** RESTful over HTTP/HTTPS, định dạng dữ liệu mặc định là JSON.

---

## 1. Các Design Pattern được áp dụng

### Pattern 1: RESTful Resource Modeling & Hierarchical URI

GitHub ánh xạ toàn bộ thực thể hệ thống thành danh từ số nhiều và biểu diễn quan hệ cha - con qua đường dẫn phân cấp rõ ràng.

- **Đặc điểm:** Sử dụng đúng chuẩn HTTP methods (`GET`, `POST`, `PATCH`, `DELETE`) để diễn đạt hành động thay vì nhúng động từ vào URL.
- **Ví dụ:**
  - `GET /repos/{owner}/{repo}/issues`: Lấy danh sách Issue thuộc về Repo.
  - `POST /repos/{owner}/{repo}/issues/{issue_number}/comments`: Thêm một bình luận mới vào một Issue cụ thể.
  - `PATCH /repos/{owner}/{repo}/issues/{issue_number}`: Cập nhật một phần dữ liệu Issue.

### Pattern 2: Cursor & Keyset Pagination kết hợp Link Header (RFC 5988)

Để xử lý phân trang cho tập dữ liệu lớn mà không làm nặng client hay phụ thuộc hoàn toàn vào offset database, GitHub tách biệt siêu dữ liệu phân trang ra khỏi payload JSON.

- **Đặc điểm:** Thay vì gói danh sách kết quả vào wrapper object `{ "data": [...], "pagination": {...} }`, GitHub trả về trực tiếp một mảng JSON `[...]` và chuyển toàn bộ liên kết điều hướng phân trang vào response header `Link`.
- **Ví dụ Header:**

```http
Link: <https://api.github.com/repositories/1234/issues?page=2>; rel="next",
      <https://api.github.com/repositories/1234/issues?page=50>; rel="last"
```

- **Lợi ích:** Giữ cấu trúc payload tinh gọn, client chỉ cần đọc header `Link` để fetch trang tiếp theo (`rel="next"`), đồng thời ở các endpoint sự kiện lớn (như Events/Audit Logs), GitHub hỗ trợ cơ chế seek theo con trỏ thời gian/ID để tránh lỗi lệch dữ liệu khi ghi mới.

### Pattern 3: Optimistic Concurrency Control qua ETag (Conditional Requests)

GitHub hạn chế nghẽn băng thông và ngăn chặn tình trạng ghi đè đồng thời (lost updates) bằng việc tận dụng bộ header chuẩn HTTP.

- **Đặc điểm:** Mỗi resource trả về kèm header `ETag` (băm nội dung). Khi client truy vấn lại hoặc muốn cập nhật, client gửi kèm `If-None-Match` hoặc `If-Match`.
- **Ví dụ:**
  - **Request:** `GET /repos/octocat/Hello-World` kèm header `If-None-Match: "644b5b01..."`.
  - **Response:** Nếu dữ liệu chưa đổi, GitHub trả về `304 Not Modified` với body rỗng. Lượt gọi này không làm tốn thêm quota tốc độ tải và giảm tải xử lý cho server.

### Pattern 4: Granular Rate Limiting via Headers

- **Đặc điểm:** Thay vì để client đoán khi nào mình bị chặn, GitHub trả về tường minh hạn mức và cửa sổ thời gian làm mới ngay trong mỗi response headers:
  - `x-ratelimit-limit`: Số request tối đa trong 1 giờ.
  - `x-ratelimit-remaining`: Số request còn lại.
  - `x-ratelimit-reset`: Thời điểm quota được hồi phục (theo chuẩn epoch timestamp UTC).
- Mã lỗi `429 Too Many Requests` hoặc `403 Forbidden` (với nội dung `rate limit exceeded`) khi vượt ngưỡng.

### Pattern 5: Content Negotiation qua Vendor MIME Types

- **Đặc điểm:** GitHub cho phép client kiểm soát định dạng dữ liệu nhận về thông qua header `Accept` bằng vendor-specific media type (`application/vnd.github.v3+json` hoặc nhận raw HTML rendered từ Markdown với `application/vnd.github.html+json`). Điều này giúp kiểm soát phiên bản API (API versioning) linh hoạt mà không bắt buộc phải thay đổi tiền tố URL (`/v1/`, `/v2/`).

---

## 2. Các Anti-Pattern được chỉ ra

### Anti-pattern chính: Over-fetching & "Chatty I/O" (N+1 Problem ở tầng API Client)

- **Bản chất của vấn đề:** GitHub REST API v3 áp dụng mô hình REST nghiêm ngặt, dẫn đến cấu trúc dữ liệu bị phân mảnh thành nhiều resource độc lập. Khi một ứng dụng client (như Dashboard hoặc Mobile App) cần hiển thị một màn hình tổng hợp, API này bộc lộ rõ hai nhược điểm:
  - **Over-fetching:** Endpoint `GET /repos/{owner}/{repo}` trả về một JSON object khổng lồ với hơn 70 trường dữ liệu (từ `license`, `permissions`, `stats` cho tới vô số URL template phụ) dù client đôi khi chỉ cần trường `name` và `stargazers_count`.
  - **Chatty I/O (Gọi quá nhiều round-trips):** Nếu muốn hiển thị danh sách 10 Pull Request mới nhất kèm danh sách file thay đổi và commit status của từng PR, client phải:
    1. Gọi 1 request: `GET /repos/{owner}/{repo}/pulls?per_page=10`
    2. Sau đó gọi thêm 10 request: `GET /repos/{owner}/{repo}/pulls/{number}/files`
    3. Và thêm 10 request: `GET /repos/{owner}/{repo}/commits/{sha}/status`
    - **Tổng cộng:** 21 requests mạng liên tiếp cho một màn hình cơ bản.
- **Hậu quả:** Gây lãng phí tài nguyên mạng di động, tăng latency do round-trip time (RTT), nhanh chóng làm cạn kiệt rate-limit quota của client và tăng tải xử lý đồng thời lên server.
- **Cách khắc phục thực tế:**
  - **Ở chuẩn REST:** Hỗ trợ Sparse Fieldsets (cho phép truyền `?fields=name,stargazers_count`) hoặc Composite Resource / Compound Document (nhúng sẵn sub-resources thông qua tham số query như `?embed=files,statuses`).
  - **Chính GitHub đã giải quyết:** Đây là lý do cốt lõi khiến GitHub phải xây dựng và phát hành **GitHub GraphQL API (v4)** để cho phép client tự định nghĩa chính xác cấu trúc dữ liệu cần lấy chỉ trong 1 single round-trip.

### Anti-pattern phụ (Điểm trừ về thiết kế): Polling Anti-pattern cho trạng thái bất đồng bộ

- **Bản chất:** Ở các tác vụ tốn thời gian như chạy GitHub Actions Workflow hoặc tạo Archive Git repository (`.zip` download), nhiều endpoint của GitHub không trả về trực tiếp webhook callback hay cơ chế Push notification qua WebSocket/SSE, mà bắt client phải liên tục gửi request thăm dò (polling) theo chu kỳ (ví dụ cứ 3s lại `GET /repos/{owner}/{repo}/actions/runs/{run_id}`) để kiểm tra `status: "completed"`.
- **Hậu quả:** Gây lãng phí băng thông và CPU của cả hai bên khi trạng thái chưa thay đổi. Giải pháp tối ưu hơn là cung cấp Server-Sent Events (SSE) hoặc Webhook delivery cho từng job riêng lẻ.
