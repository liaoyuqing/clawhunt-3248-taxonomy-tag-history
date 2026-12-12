# 复现 README 中的 curl 示例：先启动 uvicorn，设置 DEMO_BASE_URL 与 DEMO_PRIVATE_KEY_PATH。
# 令牌由仓库里的 app.security.encode_token 用本地私钥签 RS256（服务端只用公钥验签）。
# 可用 python scripts/dev_token.py --out-dir <临时目录> 生成密钥对与示例令牌。
param(
    [string]$BaseUrl = $env:DEMO_BASE_URL
)
$ErrorActionPreference = "Stop"
if ([string]::IsNullOrWhiteSpace($BaseUrl)) {
    throw "请先设置 DEMO_BASE_URL（例：DEMO_BASE_URL=http://<host>:8123）"
}
if ([string]::IsNullOrWhiteSpace($env:DEMO_PRIVATE_KEY_PATH)) {
    throw "请先设置 DEMO_PRIVATE_KEY_PATH（指向与服务端 TAXONOMY_JWT_PUBLIC_KEY 配对的私钥 PEM）"
}
if (-not (Test-Path -LiteralPath $env:DEMO_PRIVATE_KEY_PATH)) {
    throw "DEMO_PRIVATE_KEY_PATH 指向的文件不存在：$env:DEMO_PRIVATE_KEY_PATH"
}
$python = if ($env:DEMO_PYTHON) { $env:DEMO_PYTHON } else { "python" }
$repoRoot = Split-Path -Parent $PSScriptRoot
$env:PYTHONPATH = if ([string]::IsNullOrWhiteSpace($env:PYTHONPATH)) { $repoRoot } else { "$repoRoot;$env:PYTHONPATH" }
$org = "11111111-1111-4111-8111-111111111111"
$site = "22222222-2222-4222-8222-222222222222"
$user = "33333333-3333-4333-8333-333333333333"
$other = "44444444-4444-4444-8444-444444444444"
$json = @("-H", "Content-Type: application/json")
$work = Join-Path $env:TEMP ("taxonomy-curl-" + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Path $work | Out-Null
$utf8 = New-Object System.Text.UTF8Encoding($false)

function New-Token([string]$orgId, [string]$siteId, [string]$userId) {
    $code = "import os,time;from app.security import encode_token;now=int(time.time());" +
        "priv=open(os.environ['DEMO_PRIVATE_KEY_PATH'],encoding='utf-8').read();" +
        "print(encode_token({'sub':'$userId','org_id':'$orgId','site_id':'$siteId','exp':now+3600,'iat':now}," +
        "private_key=priv,alg='RS256',kid=(os.environ.get('TAXONOMY_JWT_KID') or None)))"
    $token = & $python -c $code
    if ($LASTEXITCODE -ne 0 -or [string]::IsNullOrWhiteSpace($token)) {
        throw "签发演示令牌失败：检查 DEMO_PYTHON 是否指向装好依赖的解释器，且在仓库根目录运行"
    }
    return $token.Trim()
}

$token = if ([string]::IsNullOrWhiteSpace($env:DEMO_TOKEN)) { New-Token $org $site $user } else { $env:DEMO_TOKEN.Trim() }
$otherToken = if ([string]::IsNullOrWhiteSpace($env:DEMO_OTHER_TOKEN)) { New-Token $other $site $user } else { $env:DEMO_OTHER_TOKEN.Trim() }
$auth = @("-H", "Authorization: Bearer $token")
$authOther = @("-H", "Authorization: Bearer $otherToken")

function Save-Body([string]$name, [string]$body) {
    $path = Join-Path $work $name
    [System.IO.File]::WriteAllText($path, $body, $utf8)
    return $path
}

function Invoke-Step([string]$title, [string[]]$arguments) {
    Write-Output ""
    Write-Output "### $title"
    $response = & curl.exe -s -w ' [HTTP %{http_code}]\n' @arguments
    Write-Output $response
}

$createBody = Save-Body "create.json" '{"name":"会员等级","definition":"会员成长体系等级","aliases":["等级","vip"]}'
$createArgs = @("-X", "POST", "$BaseUrl/api/taxonomy/tags") + $json + $auth + @("-d", "@$createBody")
$createResp = Join-Path $work "create-response.json"
$createStatus = & curl.exe -s -o $createResp -w "%{http_code}" @createArgs
Write-Output ""
Write-Output "### 1. 新建标签"
$createJson = [System.IO.File]::ReadAllText($createResp)
Write-Output $createJson
Write-Output ("[HTTP " + ($createStatus -join "") + "]")
$tagId = ($createJson | ConvertFrom-Json).id
if (-not $tagId) { throw "创建标签失败，无法继续" }

$patch1 = Save-Body "patch1.json" '{"definition":"会员成长体系等级（含付费会员）","expected_version":1}'
Invoke-Step "2. 修改定义（version 1 -> 2）" (@("-X", "PATCH", "$BaseUrl/api/taxonomy/tags/$tagId") + $json + $auth + @("-d", "@$patch1"))

$patch2 = Save-Body "patch2.json" '{"name":"会员等级V3","expected_version":2}'
Invoke-Step "3. 再改一次名称（version 2 -> 3）" (@("-X", "PATCH", "$BaseUrl/api/taxonomy/tags/$tagId") + $json + $auth + @("-d", "@$patch2"))

Invoke-Step "4. 历史列表（时间倒序）" ($auth + @("$BaseUrl/api/taxonomy/tags/$tagId/history"))

Invoke-Step "5. 版本快照 version=2" ($auth + @("$BaseUrl/api/taxonomy/tags/${tagId}?version=2"))

$stale = Save-Body "stale.json" '{"name":"越界写","expected_version":1}'
Invoke-Step "6. 过期版本写入被拒 409" (@("-X", "PATCH", "$BaseUrl/api/taxonomy/tags/$tagId") + $json + $auth + @("-d", "@$stale"))

Invoke-Step "7. 版本越界 422" ($auth + @("$BaseUrl/api/taxonomy/tags/${tagId}?version=99"))
Invoke-Step "7b. 非法 version 参数 422 validation_error（不落库）" ($auth + @("$BaseUrl/api/taxonomy/tags/${tagId}?version=abc"))

Invoke-Step "8. 跨组织 404（不泄露存在性）" ($authOther + @("$BaseUrl/api/taxonomy/tags/$tagId"))

Invoke-Step "9. 不存在的 id 404" ($auth + @("$BaseUrl/api/taxonomy/tags/aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"))

# 鉴权分支：无令牌 401 auth_required；伪造身份头 + 有效令牌仍取 claims
Invoke-Step "10. 无令牌 401 auth_required" (@("$BaseUrl/api/taxonomy/tags/$tagId"))
Invoke-Step "11. 伪造 X-Org-Id + 有效令牌仍按 claims 取作用域" (
    @("-H", "X-Org-Id: 99999999-9999-4999-8999-999999999999") + $auth + @("$BaseUrl/api/taxonomy/tags/$tagId")
)

Invoke-Step "12. 软删除" (@("-X", "DELETE", "$BaseUrl/api/taxonomy/tags/$tagId") + $auth)
Invoke-Step "13. 删除后查询 404" ($auth + @("$BaseUrl/api/taxonomy/tags/$tagId"))

Remove-Item -Recurse -Force $work
Write-Output ""
Write-Output "### done"
