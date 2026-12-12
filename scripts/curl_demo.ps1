# 复现 README 中的 curl 示例：先启动 uvicorn，并设置 DEMO_BASE_URL 指向服务地址。
param(
    [string]$BaseUrl = $env:DEMO_BASE_URL
)
$ErrorActionPreference = "Stop"
if ([string]::IsNullOrWhiteSpace($BaseUrl)) {
    throw "请先设置 DEMO_BASE_URL（例：DEMO_BASE_URL=http://<host>:8123）"
}
$org = "11111111-1111-4111-8111-111111111111"
$site = "22222222-2222-4222-8222-222222222222"
$user = "33333333-3333-4333-8333-333333333333"
$other = "44444444-4444-4444-8444-444444444444"
$identity = @("-H", "X-Org-Id: $org", "-H", "X-Site-Id: $site", "-H", "X-User-Id: $user")
$json = @("-H", "Content-Type: application/json")
$work = Join-Path $env:TEMP ("taxonomy-curl-" + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Path $work | Out-Null
$utf8 = New-Object System.Text.UTF8Encoding($false)

function Save-Body([string]$name, [string]$body) {
    $path = Join-Path $work $name
    [System.IO.File]::WriteAllText($path, $body, $utf8)
    return $path
}

function Invoke-Step([string]$title, [string[]]$arguments) {
    Write-Output ""
    Write-Output "### $title"
    Write-Output ("curl " + ($arguments -join " "))
    $response = & curl.exe -s -w ' [HTTP %{http_code}]\n' @arguments
    Write-Output $response
}

$createBody = Save-Body "create.json" '{"name":"会员等级","definition":"会员成长体系等级","aliases":["等级","vip"]}'
$createArgs = @("-X", "POST", "$BaseUrl/api/taxonomy/tags") + $json + $identity + @("-d", "@$createBody")
$createResp = Join-Path $work "create-response.json"
$createStatus = & curl.exe -s -o $createResp -w "%{http_code}" @createArgs
Write-Output ""
Write-Output "### 1. 新建标签"
Write-Output ("curl " + ($createArgs -join " "))
$createJson = [System.IO.File]::ReadAllText($createResp)
Write-Output $createJson
Write-Output ("[HTTP " + $createStatus + "]")
$tagId = ($createJson | ConvertFrom-Json).id
if (-not $tagId) { throw "创建标签失败，无法继续" }

$patch1 = Save-Body "patch1.json" '{"definition":"会员成长体系等级（含付费会员）","expected_version":1}'
Invoke-Step "2. 修改定义（version 1 -> 2）" (@("-X", "PATCH", "$BaseUrl/api/taxonomy/tags/$tagId") + $json + $identity + @("-d", "@$patch1"))

$patch2 = Save-Body "patch2.json" '{"name":"会员等级V3","expected_version":2}'
Invoke-Step "3. 再改一次名称（version 2 -> 3）" (@("-X", "PATCH", "$BaseUrl/api/taxonomy/tags/$tagId") + $json + $identity + @("-d", "@$patch2"))

Invoke-Step "4. 历史列表（时间倒序）" ($identity + @("$BaseUrl/api/taxonomy/tags/$tagId/history"))

Invoke-Step "5. 版本快照 version=2" ($identity + @("$BaseUrl/api/taxonomy/tags/${tagId}?version=2"))

$stale = Save-Body "stale.json" '{"name":"越界写","expected_version":1}'
Invoke-Step "6. 过期版本写入被拒 409" (@("-X", "PATCH", "$BaseUrl/api/taxonomy/tags/$tagId") + $json + $identity + @("-d", "@$stale"))

Invoke-Step "7. 版本越界 422" ($identity + @("$BaseUrl/api/taxonomy/tags/${tagId}?version=99"))

Invoke-Step "8. 跨组织 403" (@("-H", "X-Org-Id: $other", "-H", "X-Site-Id: $site", "-H", "X-User-Id: $user") + @("$BaseUrl/api/taxonomy/tags/$tagId"))

Invoke-Step "9. 不存在的 id 404" ($identity + @("$BaseUrl/api/taxonomy/tags/aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"))

Invoke-Step "10. 软删除" (@("-X", "DELETE", "$BaseUrl/api/taxonomy/tags/$tagId") + $identity)
Invoke-Step "11. 删除后查询 404" ($identity + @("$BaseUrl/api/taxonomy/tags/$tagId"))

Remove-Item -Recurse -Force $work
Write-Output ""
Write-Output "### done"