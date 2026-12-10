# SOP 跳过原因 AI 归类建议与复核队列（S6-SOPR-005）

订阅：SOP 步骤运行的「未命中/跳过」原因原文 → AI 给出编码建议 → 进入复核队列 → 人工决定后才回写正式 `skip_reason_code`。
全部数据为虚构样例；不调用任何境外模型服务，模型网关地址与密钥只从环境变量读取，未配置时自动降级为接口桩（结果里 `stub=true`）。

## 安装（Python 3.11 实测）

需要可连接的 PostgreSQL（建表与查询都走它，不支持 SQLite）。依赖版本已固定，装完即可跑。

```bash
python -m venv .venv
# Windows PowerShell: .venv\Scripts\Activate.ps1
# macOS / Linux: source .venv/bin/activate
python -m pip install -r requirements.txt
```

`requirements.txt` 固定版本：fastapi 0.166.0、uvicorn 0.56.0、SQLAlchemy 2.1.10、psycopg[binary] 3.3.10、alembic 1.20.1、pytest 9.2.0、httpx 0.29.0、pydantic 2.14.4。

## 目录

```
app/            服务层：配置、模型、归类、复核裁决、HTTP 路由
migrations/     Alembic（schema 取自 DB_SCHEMA，不写死）
prompts/        归类提示词 skip-reason-v1
data/           编码表 + 150 条虚构评测集（人工标注 label_code）
scripts/        migrate / seed_demo_data / batch_classify / evaluate
docs/           eval_report.md（评测报告）+ make_logs.py + ac4_scan.py
evidence/       真实运行日志（pytest / 批处理 / 评测 / AC4 扫描）
tests/          pytest 用例（含故意改坏的反例）
```

## 环境变量

| 变量 | 必填 | 说明 |
| --- | --- | --- |
| `DATABASE_URL` | 是 | PostgreSQL 连接串，缺了直接报错，不回落 |
| `DB_SCHEMA` | 否 | 默认 `c3075`；所有建表/查询走该 schema（`search_path=<schema>,public`） |
| `TEST_DATABASE_URL` / `TEST_DB_SCHEMA` | 否 | 仅测试用；TEST_DB_SCHEMA 默认 `c3075_test`，用例启动时 DROP SCHEMA CASCADE 重建 |
| `MODEL_GATEWAY_BASE_URL` / `MODEL_GATEWAY_API_KEY` | 否 | 客户内网网关，两者都配才走 HTTP；否则接口桩 |
| `MODEL_GATEWAY_MODEL` / `MODEL_GATEWAY_TIMEOUT_S` | 否 | 模型名 / 超时（默认 15s） |
| `SKIP_REASON_CONFIDENCE_THRESHOLD` | 否 | 低于它标记「需重点复核」，默认 0.50（= 评测建议阈值） |
| `SKIP_REASON_BATCH_LIMIT` | 否 | 单批上限，默认 200 |

## 三步跑通（任何 schema 都行）

```bash
# 1) 建表（schema 不存在会自动创建）
python scripts/migrate.py
# 2) 灌 150 条虚构评测数据（换一个 org-id 就是新租户）
python scripts/seed_demo_data.py --org-id 2f6a5a55-1111-4a2b-9d6c-000000307500 --reset
# 3) 批处理只写复核队列 + 一键评测
python scripts/batch_classify.py --org-id 2f6a5a55-1111-4a2b-9d6c-000000307500 --limit 200
python scripts/evaluate.py --org-id 2f6a5a55-1111-4a2b-9d6c-000000307500 --json-out evidence/eval_report.json --md-out docs/eval_report.md
```

复核接口：

```bash
export APP_ORG=<org_id> REVIEWER=<reviewer_id>
curl -s "http://127.0.0.1:8000/api/sop-review/skip-reason-reviews?status=pending&priority_only=true&limit=20" \
  -H "X-Org-Id: $APP_ORG" -H "X-Reviewer-Id: $REVIEWER"
curl -s -X POST "http://127.0.0.1:8000/api/sop-review/skip-reason-reviews/<review_id>/decision" \
  -H "Content-Type: application/json" -H "X-Org-Id: $APP_ORG" -H "X-Reviewer-Id: $REVIEWER" \
  -d '{"decision":"accept"}'
```

`decision`：`accept`（采纳建议，仅当建议不是 other_with_text 才回写）、`edit`（必须给 `edited_code` 且属于 is_active 编码）、`reject`（不回写）。冲突码：404 review_not_found、409 already_decided、422 invalid_decision / code_not_in_whitelist。

## 测试

```bash
export DATABASE_URL='postgresql+psycopg://<user>:<password>@<host>:<port>/<dbname>'
export TEST_DB_SCHEMA=c3075_review      # 换任意 schema 名验证不依赖默认值
python -m pytest -q -p no:cacheprovider -rA
# 一键重生成 evidence/*.log
python docs/make_logs.py
```

## 红线与实现位置

- 建议只进队列：`app/services/classifier.py: run_batch()` 只 `session.add(SopSkipReasonReview)`，`BatchResult.write_targets=('sop_skip_reason_review',)`；`scripts/batch_classify.py` 另挂 SQL 审计钩子，出现非队列表的写语句直接抛错。
- 白名单外编码回落：`app/services/codes.py: normalize_code()`，非字符串/空白/大小写不符/停用码一律 `other_with_text`。
- 回写只发生在复核决定之后：`app/services/review.py: decide()`。
- 不涉及金额：无任何金额字段，测试里对整个 SQL 语句做金额字段扫描。
- 不写死 schema：`app/config.py: sqlalchemy_url()` 由参数拼 `search_path`；口令里的 `#`/`@` 会重新百分号编码（否则请求会悄悄落到 public schema）。

## 已知限制

- 评测数字来自接口桩（关键词判定），是链路可用性证明和上界参考；接入客户网关后需用同一份 150 条重新评测。
- 编码表里 `customer_unreachable` 只有 5 条标注，样本偏少，召回率波动大。
