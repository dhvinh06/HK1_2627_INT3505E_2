param(
    [string]$BaseUrl = "http://localhost:8000",
    [string]$LogFile = "verify_security_output.log"
)

$ErrorActionPreference = "Continue"
$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$logPath = Join-Path $scriptDir $LogFile

function Write-Section($title) {
    $line = "======================================================================"
    "`n$line`n$title`n$line" | Tee-Object -FilePath $logPath -Append
}

function Invoke-CurlLogged([string[]]$CurlArgs, [string]$JsonBody = $null) {
    $tmpFile = $null
    $finalArgs = @("-sS", "-i") + $CurlArgs
    if (-not [string]::IsNullOrEmpty($JsonBody)) {
        $tmpFile = [System.IO.Path]::GetTempFileName()
        [System.IO.File]::WriteAllText($tmpFile, $JsonBody, (New-Object System.Text.UTF8Encoding $false))
        $finalArgs += @("-H", "Content-Type: application/json", "--data-binary", "@$tmpFile")
    }
    try {
        $lines = & curl.exe @finalArgs 2>&1
    } finally {
        if ($tmpFile -and (Test-Path $tmpFile)) { Remove-Item $tmpFile -Force }
    }
    $text = ($lines -join "`n")
    $text | Out-File -FilePath $logPath -Append -Encoding utf8
    Write-Host $text
    return $lines
}

"SOA Week 10 - Bai 2 Security Verification Log ($(Get-Date -Format 'yyyy-MM-dd HH:mm:ss'))" | Out-File -FilePath $logPath -Encoding utf8

Write-Section "1. Security Headers Check (GET /healthz)"
Invoke-CurlLogged @("$BaseUrl/healthz") | Out-Null

Write-Section "2a. 401 Unauthorized - Missing Token (GET /posts)"
Invoke-CurlLogged @("$BaseUrl/posts") | Out-Null

Write-Section "2b. 401 Unauthorized - Invalid Token (GET /posts)"
Invoke-CurlLogged @("-H", "Authorization: Bearer invalid.jwt.token", "$BaseUrl/posts") | Out-Null

Write-Section "2c. 401 Unauthorized - Expired Token (GET /posts)"
$expiredToken = docker compose -f (Join-Path $scriptDir "docker-compose.yml") exec -T app python -c "import jwt, time, os; print(jwt.encode({'sub':'1','type':'access','scopes':['posts:read'],'exp':int(time.time())-60}, os.environ['JWT_SECRET'], algorithm='HS256'))" 2>$null
if (-not $expiredToken) {
    $expiredToken = "invalid.expired.token"
}
$expiredToken = $expiredToken.Trim()
Invoke-CurlLogged @("-H", "Authorization: Bearer $expiredToken", "$BaseUrl/posts") | Out-Null

Write-Section "3. Login Valid Credentials (POST /auth/login -> 200 OK + Cache-Control: no-store)"
$loginLines = Invoke-CurlLogged @("-X", "POST", "$BaseUrl/auth/login") '{"email":"an@vnu.edu.vn","password":"Password123!"}'
$bodyLine = ($loginLines | Where-Object { $_.Trim().StartsWith("{") } | Select-Object -Last 1)
$accessToken = ($bodyLine | ConvertFrom-Json).access_token

Write-Section "4. 400 Bad Request - Invalid Payload Schema (POST /posts)"
Invoke-CurlLogged @("-X", "POST", "-H", "Authorization: Bearer $accessToken", "$BaseUrl/posts") '{"content":"   ","visibility":"super_secret","unknown_field":123}' | Out-Null

Write-Section "5a. 201 Created - Valid Token & Valid Payload (POST /posts)"
Invoke-CurlLogged @("-X", "POST", "-H", "Authorization: Bearer $accessToken", "$BaseUrl/posts") '{"content":"Verified secure post from Week 10","visibility":"public"}' | Out-Null

Write-Section "5b. 200 OK - Read Posts with Valid Token (GET /posts)"
Invoke-CurlLogged @("-H", "Authorization: Bearer $accessToken", "$BaseUrl/posts") | Out-Null

Write-Section "5c. Anti-BOLA Check - Access Binh's Private Post #3 as An (GET /posts/3 -> 404)"
Invoke-CurlLogged @("-H", "Authorization: Bearer $accessToken", "$BaseUrl/posts/3") | Out-Null

Write-Section "6. 429 Too Many Requests - Rate Limit Exceeded on Protected Endpoint (10/min by u:<sub>)"
for ($i = 1; $i -le 11; $i++) {
    $resp = & curl.exe -sS -i -H "Authorization: Bearer $accessToken" "$BaseUrl/posts" 2>&1
    $statusLine = ($resp | Select-Object -First 1)
    $rlHeaders = ($resp | Select-String -Pattern "^(X-RateLimit-|Retry-After:)" | ForEach-Object { $_.Line }) -join " | "
    "Request #$i -> $statusLine | $rlHeaders" | Tee-Object -FilePath $logPath -Append
    if ($statusLine -match "429") {
        "`n--- Full 429 Protected Response ---" | Tee-Object -FilePath $logPath -Append
        ($resp -join "`n") | Tee-Object -FilePath $logPath -Append
        break
    }
}

Write-Section "7. 429 Too Many Requests - Rate Limit Exceeded on /auth/login (5/min by IP)"
$tmpWrong = [System.IO.Path]::GetTempFileName()
[System.IO.File]::WriteAllText($tmpWrong, '{"email":"an@vnu.edu.vn","password":"WrongPassword!"}', (New-Object System.Text.UTF8Encoding $false))
try {
    for ($i = 1; $i -le 6; $i++) {
        $resp = & curl.exe -sS -i -X POST -H "Content-Type: application/json" --data-binary "@$tmpWrong" "$BaseUrl/auth/login" 2>&1
        $statusLine = ($resp | Select-Object -First 1)
        $rlHeaders = ($resp | Select-String -Pattern "^(X-RateLimit-|Retry-After:)" | ForEach-Object { $_.Line }) -join " | "
        "Login attempt #$i -> $statusLine | $rlHeaders" | Tee-Object -FilePath $logPath -Append
        if ($statusLine -match "429") {
            "`n--- Full 429 Login Response ---" | Tee-Object -FilePath $logPath -Append
            ($resp -join "`n") | Tee-Object -FilePath $logPath -Append
            break
        }
    }
} finally {
    Remove-Item $tmpWrong -Force
}

Write-Host "`nDone! Full verification output saved to: $logPath"
