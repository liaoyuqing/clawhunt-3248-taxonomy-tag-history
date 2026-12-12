# clawhunt-3248-taxonomy-tag-history

会员空间平台的标签字典服务：标签（`taxonomy_tag`）每次修改生效时 `version` 加 1，
同事务写入一条历史（`taxonomy_tag_history`），并支持按版本号回溯任意历史快照。

- 技术栈：Python 3.11+ / FastAPI / SQLAlchemy 2 / Alembic / PostgreSQL 16（测试亦可跑 SQLite）
- 本仓库只使用虚构数据，不含任何真实客户名称、域名或凭据

## 目录

```
app/                 FastAPI 应用（config/errors/models/schemas/service/db/deps/routers）
alembic/             迁移环境与 0001_create_taxonomy_tag_tables 迁移
scripts/             verify_offline.py（离线自检）、dev_token.py（本地密钥对/令牌）、curl_demo.ps1
tests/               pytest 用例（ac1/ac2/ac3、错误路径、并发、迁移、PG16）
docs/checks/         真实运行日志（pytest / verify / curl / 匿名复核）
```

## 安装

```bash
python -m venv .venv
.venv/bin/pip install -r requirements.txt   # Windows: .venv\Scripts\pip install -r requirements.txt
```

## 配置

配置只从环境变量读取，仓库内不存在任何密钥文件：

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `DATABASE_URL` | `sqlite:///./taxonomy_tag.db` | 生产为 `postgresql+psycopg://...`；测试由夹具覆盖 |
| `SQL_ECHO` | `0` | `1` 时打印 SQL |
| `HISTORY_PAGE_SIZE` | `100` | `GET /history` 的默认分页大小（上限 500） |
| `TAXONOMY_JWT_PUBLIC_KEY` | 无（生产必填） | 验签用 RSA 公钥 PEM，也可写 `@/path/pub.pem` 从文件读；缺失且未开开发模式时拒绝启动 |
| `TAXONOMY_JWT_KID` | 空 | 可选；配置后要求令牌 header 的 `kid` 与之一致（接 JWKS 时按 kid 取公钥的落点） |
| `TAXONOMY_ALLOW_HS256` | `0` | 仅本地开发：`1` 时允许 HS256 对称令牌（须同时配 `TAXONOMY_JWT_SECRET`，≥16 字符），启动日志打印 `[warn] HS256 dev mode` |
| `TAXONOMY_JWT_SECRET` | 空 | 只在 HS256 开发模式下使用，生产不配置 |
| `TEST_DATABASE_URL` | 空 | 仅测试用；设置后 PG16 用例生效，否则 skip |

密钥只从环境变量读，仓库里只有 `.env.example`（不含真实值）。**默认非对称验签**：服务只持公钥，
私钥留在签发服务；启动前缺公钥会直接报错：

```text
RuntimeError: 缺少环境变量 TAXONOMY_JWT_PUBLIC_KEY（PEM 公钥），拒绝启动：验签方只持公钥，私钥由签发服务保管；本地开发可用 TAXONOMY_ALLOW_HS256=1 + TAXONOMY_JWT_SECRET
```

## 迁移

```bash
export DATABASE_URL='postgresql+psycopg://<user>:<password>@<host>:5432/<db>'
alembic upgrade head
alembic downgrade base          # 回滚
alembic upgrade head --sql      # 离线 DDL，不连库
```

0001 迁移建两张表：`taxonomy_tag`（业务列 + 统一审计列 + `version` 默认 1）与
`taxonomy_tag_history`（变更后快照 + `before_*` 四列 + `changed_fields`）。索引：
`ix_taxonomy_tag_org_site`、`ix_taxonomy_tag_parent_id`、
部分唯一索引 `uq_taxonomy_tag_org_site_name_active (org_id, site_id, name) WHERE deleted_at IS NULL`、
`ix_taxonomy_tag_history_tag_created_at`、`ix_taxonomy_tag_history_org_site`；
约束：主键、`fk_taxonomy_tag_parent_id`（`ON DELETE SET NULL`）、
`fk_taxonomy_tag_history_tag_id`（`ON DELETE CASCADE`）、
`uq_taxonomy_tag_history_tag_version (tag_id, version)`、`ck_taxonomy_tag_version_positive`、
`ck_taxonomy_tag_name_not_empty`。

## 启动

```bash
# 生产：只给公钥；私钥由统一鉴权服务保管
export TAXONOMY_JWT_PUBLIC_KEY="$(cat /path/pub.pem)"   # 或 TAXONOMY_JWT_PUBLIC_KEY=@/path/pub.pem
export TAXONOMY_JWT_KID="auth-2026-01"                 # 可选，接 JWKS 时用于选钥
uvicorn app.asgi:app --host 0.0.0.0 --port 8000

# 本地开发（不推荐用于任何共享环境）：对称模式，启动会打印 [warn] HS256 dev mode
export TAXONOMY_ALLOW_HS256=1
export TAXONOMY_JWT_SECRET='<至少 16 字符的随机串>'
```

## 接口

所有接口都在 `/api/taxonomy/tags` 下，必须带 `Authorization: Bearer <JWT>`。令牌默认用 **RS256** 签名，
服务端只持公钥验签（算法不在白名单、拿公钥 PEM 当 HMAC 密钥的 HS256、`alg=none` 一律 401）。
claims 契约：`sub`（用户 id）、`org_id`、`site_id` 必须是 UUID 字符串，`exp` 必填，`nbf` 可选。
组织与站点作用域**只从 claims 取**；`X-Org-Id` / `X-Site-Id` / `X-User-Id` 等请求头一律忽略。

下面的示例用 `$BASE_URL` 代表服务地址、`$TOKEN` 代表有效令牌。本地演示可让脚本生成一次性密钥对：

```bash
python scripts/dev_token.py --out-dir /tmp/taxonomy-devkeys
# 输出 TAXONOMY_JWT_PUBLIC_KEY=@.../public.pem、TAXONOMY_JWT_KID、DEMO_PRIVATE_KEY_PATH、TOKEN
# 服务端设 TAXONOMY_JWT_PUBLIC_KEY=@.../public.pem 启动，演示用私钥签下一段有效期 1 小时的令牌
```

### 1. 新建标签

```bash
curl -s -X POST "$BASE_URL/api/taxonomy/tags" \
  -H 'Content-Type: application/json' \
  -H "Authorization: Bearer $TOKEN" \
  -d '{"name":"会员等级","definition":"会员成长体系等级","aliases":["等级","vip"]}'
```

```json
{"id":"00d35dfd-6620-47a6-a33f-44aff89fa46c","org_id":"11111111-1111-4111-8111-111111111111","site_id":"22222222-2222-4222-8222-222222222222","version":1,"name":"会员等级","definition":"会员成长体系等级","parent_id":null,"aliases":["等级","vip"],"is_current":true,"changed_at":"2026-12-12T04:58:06.160884Z","changed_by":"33333333-3333-4333-8333-333333333333","created_at":"2026-12-12T04:58:06.160884Z","created_by":"33333333-3333-4333-8333-333333333333","updated_at":"2026-12-12T04:58:06.160884Z","deleted_at":null}
```

### 2. 修改（版本 +1，同事务写历史）

```bash
curl -s -X PATCH "$BASE_URL/api/taxonomy/tags/<id>" \
  -H 'Content-Type: application/json' \
  -H "Authorization: Bearer $TOKEN" \
  -H 'If-Match: "1"' \
  -d '{"definition":"会员成长体系等级（含付费会员）","expected_version":1}'
```

```json
{"id":"00d35dfd-6620-47a6-a33f-44aff89fa46c","version":2,"name":"会员等级","definition":"会员成长体系等级（含付费会员）","is_current":true,"changed_fields":["definition"],"changed_by":"33333333-3333-4333-8333-333333333333"}
```

版本号可用两种方式传递：请求体 `expected_version` 或 `If-Match` 头（`"3"`、`W/"3"`、`3`）；
两者都传且不一致返回 422。成功返回 200，不匹配返回 409 `version_conflict`。

### 3. 历史列表（时间倒序）

```bash
curl -s "$BASE_URL/api/taxonomy/tags/<id>/history?limit=20&offset=0" \
  -H "Authorization: Bearer $TOKEN"
```

```json
{"tag_id":"00d35dfd-6620-47a6-a33f-44aff89fa46c","current_version":3,"total":2,"items":[{"version":3,"name":"会员等级V3","before_name":"会员等级","changed_fields":["name"],"changed_at":"2026-12-12T04:58:06.219368","changed_by":"33333333-3333-4333-8333-333333333333"}]}
```

### 4. 指定版本快照

```bash
curl -s "$BASE_URL/api/taxonomy/tags/<id>?version=2" -H "Authorization: Bearer $TOKEN"
```

```json
{"id":"00d35dfd-6620-47a6-a33f-44aff89fa46c","version":2,"name":"会员等级","definition":"会员成长体系等级（含付费会员）","aliases":["等级","vip"],"is_current":false,"changed_at":"2026-12-12T04:58:06.194419","changed_by":"33333333-3333-4333-8333-333333333333"}
```

### 5. 软删除

```bash
curl -s -X DELETE "$BASE_URL/api/taxonomy/tags/<id>" -H "Authorization: Bearer $TOKEN"
```

存在未删除的子标签时返回 409 `has_children`；否则写 `deleted_at`，之后查该 id 一律 404。

### 错误码

| 状态 | code | 场景 |
| --- | --- | --- |
| 401 | `auth_required` | 没有 `Authorization` 头或头为空 |
| 401 | `token_invalid` | 不是 Bearer 格式、签名错、算法不在白名单（RS256；HS256 仅开发开关）、`kid` 不匹配、claims 缺失或不是 UUID、nbf 未到 |
| 401 | `token_expired` | 令牌 `exp` 已过期 |
| 404 | `tag_not_found` | id 不存在、已软删、不是 UUID，或标签属于其它组织（不泄露存在性） |
| 404 | `version_not_found` | 版本落在历史空洞里 |
| 409 | `version_conflict` | 乐观锁版本不匹配 |
| 409 | `name_conflict` | 同组织同站点下重名 |
| 409 | `has_children` | 删除仍有子标签的节点 |
| 422 | `invalid_version` / `invalid_parent` | 版本越界、上级非法 |
| 422 | `validation_error` | 参数类型/范围/长度/多余字段不合法（Pydantic 在进入业务前拦截，例如 `?version=abc`、`0`、`-1`、超大值） |

## 版本语义（关键设计）

历史行保存**变更后快照**（`name/definition/parent_id/aliases/version`），同时保存
`before_name/before_definition/before_parent_id/before_aliases` 与 `changed_fields`：

- 选「after 快照 + before_* 四列」，而不是只存 `changed_fields` 或 JSON diff：
  只存 diff 需要按版本顺序重放才能还原任意版本，一次写入错误就会污染后续所有快照；
  before_* 让 `version=1`（创建时的原始值）也能回答，因为创建本身不产生历史行。
- `GET ?version=n` 的解析顺序：`n == version` → 当前行；`n` 命中 history →
  after 快照；`n == 1` → 最早一条历史的 before_*；其余 → 404 `version_not_found`；
  `n < 1` 或 `n > version` → 422 `invalid_version`。

## 并发与事务

更新与历史插入在**同一个事务**里完成（`app/db.py:run_write` 只 commit 一次）：

1. `SELECT ... FOR UPDATE` 读取标签行（PG 上行锁串行化；SQLite 忽略该子句，靠写锁重试）；
2. 校验 `expected_version`（缺省取事务内读到的版本）；
3. `UPDATE taxonomy_tag SET ..., version = version + 1 WHERE id = ? AND version = ? AND deleted_at IS NULL`，
   `rowcount != 1` 即 409，天然防止丢版本；
4. 插入 `taxonomy_tag_history`，`(tag_id, version)` 唯一约束兜底。

**并发策略：乐观锁（版本 CAS）优先，PG 上叠加行锁。** SQLite 写锁冲突按 50–200ms 退避重试，
重试后版本已被推进则返回 409。测试用两个线程同时以 `expected_version=1` 写入，断言恰好一个
200、一个 409，最终 `version=2`、历史 1 条。客户端遇到 409 应重新拉取当前版本后重试。

无实际变更的 PATCH 不升版本、不写历史，返回 `changed_fields: []`。

## 软删除与审计列

两张表都有 `org_id/site_id/created_at/created_by/updated_at/deleted_at`：

- 软删除只写 `deleted_at`，所有读路径过滤 `deleted_at IS NULL`；部分唯一索引也带
  `WHERE deleted_at IS NULL`，删除后同名标签可重建；
- `created_by` 存操作人 UUID 字符串（`String(64)`）；历史行的 `created_by` 即该次修改的操作人，
  接口里以 `changed_by` 暴露（避免与「标签创建人 `created_by`」混淆）；
- `created_at/updated_at` 由应用写入（`utcnow()`），PG 列类型 `timestamptz`。

## 对接点（依赖工单的桩）

- **鉴权工单**：本服务只验签（`app/deps.py:get_principal` + `app/security.py:decode_token`），持
  `TAXONOMY_JWT_PUBLIC_KEY` 公钥，私钥由统一鉴权服务保管。接入 JWKS 时把公钥换成「按令牌 header 的
  `kid` 取 JWKS 公钥」即可，`decode_token` 之外的 `Principal`、路由、错误码都不变；配置
  `TAXONOMY_JWT_KID` 可先固定单钥。请求头身份一律不读，网关无需剥离客户端伪造的同名头。
  签名私钥轮换只影响签发侧，本服务改公钥后重启或热加载即可。
- **组织/站点/用户主数据**：本服务不建用户表、不加跨服务外键，`org_id/site_id/created_by`
  只做逻辑关联；接入时在此处补校验。
- **Redis**：本期无缓存/限流需求，未引入 Redis 依赖；如后续加缓存，失效键为 `tag:{id}:v{version}`
  与 `tag:{id}:history`。
- **历史推荐引擎**：只消费 `GET ?version=n`，无需感知内部存储结构。

## 测试

```bash
pytest -q                                  # 无 PG：50 passed, 4 skipped
TEST_DATABASE_URL='postgresql+psycopg://<user>:<password>@<host>:5432/<db>' pytest -q   # 54 passed
```

- `tests/test_ac1_version_increment.py`：改 3 次 → `version=4`、历史 3 条、倒序；
- `tests/test_ac2_version_snapshot.py`：`version=2` 快照名称/定义、`version=1` 来自 before_*；
- `tests/test_ac3_history_audit.py`：历史含操作人与时间、当前视图暴露最近操作人；
- `tests/test_auth_jwt.py`：RS256 有效令牌、无令牌、错签名、过期、nbf 未到、kid 不匹配、跨组织 404、
  伪造 `X-Org-Id` 仍取 claims、HS256 未开开关 401、公钥 PEM 当 HMAC 密钥的算法混淆 401、`alg=none` 401、
  缺公钥拒绝启动、HS256 开发模式接受并打印 warn；
- `tests/test_version_param.py`：`?version=` 的 `abc/0/-1/超大值/2.5` 均 422 `validation_error` 且不产生 SQL，
  合法 `2` 返回 200，越界 `99` 走 422 `invalid_version`；
- `tests/test_errors.py`：401（auth_required/token_invalid）、404（含跨组织）、409、422、`If-Match`、空操作不升版本；
- `tests/test_concurrency.py`：同版本并发两写、冲突后重试、过期版本被拒；
- `tests/test_migration.py`：PG 离线 DDL 断言、SQLite 在线升级/回滚、ORM 与迁移列集合比对；
- `tests/test_postgres_backend.py`：PG16 上 UUID/JSONB/timestamptz 落地与行锁并发（无
  `TEST_DATABASE_URL` 时 skip）。PG 用例在独立 schema `ch3248_test` 中建表，跑完即删。

## 离线自检

不需要 PG / Redis：

```bash
python scripts/verify_offline.py
# ...
# OFFLINE VERIFY OK (checks=10, dialect=sqlite, tables=2, ac=3/3)
```

## 已知限制

- 鉴权只做令牌校验，不做权限点（如「谁能改标签」）；令牌由统一鉴权服务签 RS256，私钥轮换在签发侧，
  本服务换公钥后需重启或热加载；HS256 对称模式仅供本地开发，且一旦配置公钥即被拒绝；
- 令牌一旦泄露在 `exp` 前都有效，生产应配合短有效期与吊销列表；
- 历史表不设保留期，长期运行建议按 `created_at` 归档（索引已按 `tag_id, created_at` 建好）；
- `aliases` 用 JSON 存储，不支持按别名索引检索；若需别名搜索应拆子表或加 GIN 索引；
- SQLite 仅用于本地与 CI，生产必须 PG16（行锁与 JSONB 行为按 PG 验证）。
