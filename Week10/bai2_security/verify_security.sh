#!/usr/bin/env bash
set -uo pipefail

BASE_URL="${1:-http://localhost:8000}"
LOG_FILE="verify_security_output.log"

section() {
  printf "\n======================================================================\n%s\n======================================================================\n" "$1" | tee -a "$LOG_FILE"
}

echo "SOA Week 10 - Bai 2 Security Verification Log ($(date '+%Y-%m-%d %H:%M:%S'))" > "$LOG_FILE"

section "1. Security Headers Check (GET /healthz)"
curl -sS -i "$BASE_URL/healthz" | tee -a "$LOG_FILE"

section "2a. 401 Unauthorized - Missing Token (GET /posts)"
curl -sS -i "$BASE_URL/posts" | tee -a "$LOG_FILE"

section "2b. 401 Unauthorized - Invalid Token (GET /posts)"
curl -sS -i -H "Authorization: Bearer invalid.jwt.token" "$BASE_URL/posts" | tee -a "$LOG_FILE"

section "2c. 401 Unauthorized - Expired Token (GET /posts)"
EXPIRED_TOKEN=$(docker compose exec -T app python -c "import jwt, time, os; print(jwt.encode({'sub':'1','type':'access','scopes':['posts:read'],'exp':int(time.time())-60}, os.environ['JWT_SECRET'], algorithm='HS256'))" 2>/dev/null || echo "invalid.expired.token")
curl -sS -i -H "Authorization: Bearer ${EXPIRED_TOKEN}" "$BASE_URL/posts" | tee -a "$LOG_FILE"

section "3. Login Valid Credentials (POST /auth/login -> 200 OK)"
LOGIN_RESP=$(curl -sS -i -X POST -H "Content-Type: application/json" \
  -d '{"email":"an@vnu.edu.vn","password":"Password123!"}' "$BASE_URL/auth/login")
echo "$LOGIN_RESP" | tee -a "$LOG_FILE"
ACCESS_TOKEN=$(echo "$LOGIN_RESP" | awk 'BEGIN{RS="\r\n\r\n"} NR==2{print}' | python3 -c "import sys,json; print(json.load(sys.stdin)['access_token'])")

section "4. 400 Bad Request - Invalid Payload Schema (POST /posts)"
curl -sS -i -X POST -H "Authorization: Bearer ${ACCESS_TOKEN}" -H "Content-Type: application/json" \
  -d '{"content":"   ","visibility":"super_secret","unknown_field":123}' "$BASE_URL/posts" | tee -a "$LOG_FILE"

section "5a. 201 Created - Valid Token & Valid Payload (POST /posts)"
curl -sS -i -X POST -H "Authorization: Bearer ${ACCESS_TOKEN}" -H "Content-Type: application/json" \
  -d '{"content":"Verified secure post from Week 10","visibility":"public"}' "$BASE_URL/posts" | tee -a "$LOG_FILE"

section "5b. 200 OK - Read Posts with Valid Token (GET /posts)"
curl -sS -i -H "Authorization: Bearer ${ACCESS_TOKEN}" "$BASE_URL/posts" | tee -a "$LOG_FILE"

section "6. 429 Too Many Requests - Rate Limit Exceeded on Protected Endpoint (10/min)"
for i in $(seq 1 11); do
  RESP=$(curl -sS -i -H "Authorization: Bearer ${ACCESS_TOKEN}" "$BASE_URL/posts")
  STATUS=$(echo "$RESP" | head -n 1)
  echo "Request #$i -> $STATUS" | tee -a "$LOG_FILE"
  if echo "$STATUS" | grep -q "429"; then
    echo "$RESP" | tee -a "$LOG_FILE"
    break
  fi
done

section "7. 429 Too Many Requests - Rate Limit Exceeded on /auth/login (5/min by IP)"
for i in $(seq 1 6); do
  RESP=$(curl -sS -i -X POST -H "Content-Type: application/json" \
    -d '{"email":"an@vnu.edu.vn","password":"WrongPassword!"}' "$BASE_URL/auth/login")
  STATUS=$(echo "$RESP" | head -n 1)
  echo "Login attempt #$i -> $STATUS" | tee -a "$LOG_FILE"
  if echo "$STATUS" | grep -q "429"; then
    echo "$RESP" | tee -a "$LOG_FILE"
    break
  fi
done

echo "Done! Saved to $LOG_FILE"
