# API 文档（`/api`）

所有接口返回 JSON（`Content-Type: application/json; charset=utf-8`），认证通过 **HttpOnly Session Cookie** 完成（默认 `SameSite=Lax`，可用 `SESSION_COOKIE_SAMESITE` 配置；跨站部署需 HTTPS 并设置 `SameSite=None` + `Secure`）。开发期由 Vite 将 `/api` 与 WebSocket 代理到 Flask；生产环境前端独立构建（`VITE_API_BASE_URL`），Flask 只提供 `/api` 与比赛 WebSocket，不托管前端静态文件。跨源部署时，后端通过 `FRONTEND_ORIGINS` 配置受信前端来源；只有同源或受信来源会收到精确的 `Access-Control-Allow-Origin` 与 `Access-Control-Allow-Credentials: true`。

所有响应附带安全头：`Content-Security-Policy`、`X-Content-Type-Options: nosniff`、`X-Frame-Options: DENY`、`Referrer-Policy`、`Permissions-Policy`；HTTPS 部署时附带 HSTS。修改类 `/api` 请求（POST/PUT/PATCH/DELETE）若带有 `Origin` 头，必须与请求 Host 或 `FRONTEND_ORIGINS` 匹配，否则 `403 CSRF_ORIGIN`；`Origin: null` 一律拒绝。WebSocket 握手必须携带允许的 `Origin`，且已登录。限流返回 `429 RATE_LIMITED` 并带 `Retry-After` 秒数。

## 约定

- 成功：HTTP 2xx，响应体为业务对象。
- 失败：HTTP 4xx/5xx，统一结构：

```json
{
  "error": {
    "code": "VALIDATION_ERROR",
    "message": "第 1 题第 2 列不能为空"
  }
}
```

- 分页参数：`page`（默认 1）、`page_size`（默认 20，最大 100）。分页响应结构：

```json
{
  "items": [],
  "pagination": { "page": 1, "page_size": 20, "total": 0, "pages": 0 }
}
```

- 时间均为 UTC ISO8601（形如 `2026-12-14T10:00:00Z`），前端按本地时区展示。
- 题目是**自定义列**的字符串数组：`columns` 定义表头顺序，题目的 `values` 与列按位置对应，所有值以字符串传递并保留前导零、空格与末尾零（`"000123"` ≠ `"123"`，`"1250.50"` ≠ `"1250.5"`）。新建题库**不预置默认列**，`columns` 必须由创建者提供（至少 1 列）。
- 返回的用户对象**不包含** `password_hash`。
- 常见错误码：`VALIDATION_ERROR`(400)、`INVALID_JSON`(400，包括 NaN/Infinity)、`UNAUTHORIZED`(401)、`INVALID_CREDENTIALS`(401)、`FORBIDDEN`(403)、`ACCOUNT_DISABLED`(403)、`CSRF_ORIGIN`(403)、`NOT_FOUND` / `BANK_NOT_FOUND` / `SESSION_NOT_FOUND` / `COMPETITION_NOT_FOUND`(404)、`USERNAME_TAKEN`(409)、`BANK_LOCKED`(409)、`BANK_IN_USE`(409)、`INVALID_STATUS`(409)、`BANK_NOT_APPROVED`(409)、`BANK_NOT_AVAILABLE`(409)、`EMPTY_BANK`(409)、`SESSION_FINISHED`(409)、`SESSION_NOT_ACTIVE`(409)、`COMPETITION_FINISHED`(409)、`SELF_MODIFICATION`(409)、`COMPETITION_LOCKED`(409)、`COMPETITION_NOT_OPEN`(409)、`COMPETITION_NOT_RUNNING`(409)、`NOT_PARTICIPANT`(403)、`ALREADY_PARTICIPATED`(409)、`NO_PARTICIPANTS`(409)、`REASON_REQUIRED`(400)、`RATE_LIMITED`(429)、`QUOTA_EXCEEDED`(429)。分页 `page` 超过 100000 返回 400。

---

## 1. 认证

### POST `/api/auth/register`

公开。请求：

```json
{ "username": "alice", "password": "password123", "nickname": "爱丽丝", "branch": "城东支行" }
```

规则：`username` 3–32 位 `[A-Za-z0-9_.-]` 且唯一，服务端按小写保存/比较（不区分大小写）；密码 8–128 位；`nickname` 1–32；`branch` 1–64。注册即登录，默认 `role=user`。响应 `201 { "user": {...} }`。同一 IP 每 1 小时窗口最多 5 次注册请求（`REGISTER_LIMIT` / `REGISTER_WINDOW_SECONDS` 可配置，默认 5 / 3600），超出 `429 RATE_LIMITED`。

### POST `/api/auth/login`

公开。请求 `{ "username": "alice", "password": "password123", "remember": false }`；用户名不区分大小写；成功返回 `{ "user": ... }` 并写入 Session Cookie（`remember` 为 30 天、带 HttpOnly/SameSite/Secure 跟随配置）；密码错误 `401 INVALID_CREDENTIALS`；账号被禁用 `403 ACCOUNT_DISABLED`。登录失败按「IP + 用户名」和「IP」两个窗口各自原子限流（默认 10 次/15 分钟），成功后清除该用户名维度的失败记录；被限流时即使密码正确也返回 `429 RATE_LIMITED`。不存在的用户与密码错误走相同的哈希校验耗时。

### POST `/api/auth/logout`

需登录。返回 `{ "ok": true }`。

### GET `/api/auth/me`

需登录。返回 `{ "user": { "uuid", "username", "nickname", "branch", "role", "is_active", "show_error_hints", "allow_answer_revision", "created_at" } }`；未登录返回 `401 UNAUTHORIZED`。`show_error_hints` 是用户的错误单元格提示偏好，默认 `true`；`allow_answer_revision` 控制普通练习中是否允许退回修改已提交的题目，默认 `true`。

### PATCH `/api/auth/profile`

需登录，用于在「个人中心」修改当前用户资料。请求 `{ "nickname": "新昵称", "branch": "新支行" }`（至少提供一个可修改字段）；`nickname` 1–32 字，`branch` 1–64 字，非法返回 `400 VALIDATION_ERROR`。用户名暂不可修改：请求中带有不同的 `username` 返回 `400 USERNAME_IMMUTABLE` 且不修改任何字段，带原用户名则忽略。成功返回 `200 { "user": {...} }`。

### PATCH `/api/auth/preferences`

需登录。请求 `{ "show_error_hints": false, "allow_answer_revision": true }`，至少提供一个字段，每个字段必须是布尔值（否则 `400 VALIDATION_ERROR`）。更新当前用户偏好并返回 `200 { "user": {...} }`。这些偏好用于普通练习，以及未设置对应比赛级策略的比赛中。

### POST `/api/auth/change-password`

需登录。请求 `{ "current_password": "旧密码", "new_password": "至少8位的新密码" }`。当前密码错误 `400 INVALID_CURRENT_PASSWORD`（按用户限流，默认 10 次/15 分钟失败后 `429 RATE_LIMITED`）；新密码不符合 8–128 位、与当前密码相同均 `400 VALIDATION_ERROR`。成功 `200 { "ok": true }`：`session_version` 递增，当前请求的登录态刷新为新版本，其他会话、旧 remember Cookie 和该用户的其他比赛 WebSocket 立即失效；之后只能用新密码登录。

---

## 2. 题库（自定义列题目）

题库对象字段（前端显示为：`ready`＝已就绪，`pending`＝审核中，`approved`＝已通过，`rejected`＝已驳回；题库列表不显示公开题库的状态，仅本人已提交的题库显示审核状态）：

```json
{
  "uuid": "…32位hex…",
  "name": "柜面业务录入",
  "description": "",
  "status": "ready | pending | approved | rejected",
  "visibility": "public | private",
  "columns": [
    { "key": "col_9f2a1b3c", "header": "身份证号" },
    { "key": "col_1a2b3c4d", "header": "账号" },
    { "key": "col_5e6f7a8b", "header": "金额" }
  ],
  "is_competition_set": false,
  "question_count": 3,
  "reject_reason": null,
  "created_at": "…",
  "updated_at": "…",
  "owner": { "uuid": "…", "nickname": "…", "username": "…", "branch": "…" },
  "reviewed_at": null,
  "reviewer": null,
  "questions": [
    { "id": 1, "seq": 1, "values": ["11010119900307651X", "000123", "1250.50"], "created_at": "…" }
  ]
}
```

`columns` 每项是 `{key, header}`：`key` 是稳定列标识（创建时可由客户端提供 `^[A-Za-z][A-Za-z0-9_-]{0,31}$`，不提供则服务端生成 `col_<8位hex>`；更新时保留旧 key 以维持历史关联），`header` 是展示表头。`questions[].values` 按 `columns` 的位置对齐。`owner` 出现在创建/详情/审核列表；`questions` / `reviewer` 出现在详情类接口。`is_competition_set` 表示题库已被管理员指定为比赛套题（只有 `approved + public` 才能被指定）。

### GET `/api/banks?scope=available|mine|all&page=&page_size=`

需登录。`available`：所有 `approved + public` 题库；`mine`：当前用户拥有的任意状态题库；`all`：所有 `approved + public` 题库加上当前用户拥有的任意状态题库（题库页使用，含 `owner`）。

### POST `/api/banks`

需登录，任何用户均可创建（每位用户最多 20 个题库，`MAX_BANKS_PER_USER` 可配置，超出 `429 QUOTA_EXCEEDED`）。请求：`{ "name": "柜面业务录入", "description": "", "visibility": "private", "columns": [{ "header": "姓名" }, { "header": "证件号码" }, { "header": "账号" }, { "header": "金额" }] }`。`columns` **必填**且为 1–12 个 `{key?, header}` 对象（省略、空数组或字符串数组返回 `400 VALIDATION_ERROR`）。响应 `201 { "bank": {...} }`，初始 `ready`、题数 0，列 key 由服务端生成。`visibility` 默认 `private`，表示仅自己保存、自己练习的自有题库；设为 `public` 后仍需提交审核并通过才对外可见。

### POST `/api/banks/import`

需登录。解析新建题库时上传的 PDF / Excel 文件，**只返回解析结果，不创建或修改题库**。请求为 `multipart/form-data`，文件字段名 `file`。

- 支持格式：PDF（固定 7 列模板，列边界见 `backend/app/services/bank_import/pdf_table_extractor.py` 的 `X_BOUNDS`）与 Excel `.xlsx` / `.xlsm`（读取第一个有数据的工作表，首行为表头）。格式按文件头字节识别，扩展名与内容不匹配返回 `415 UNSUPPORTED_FILE_TYPE`。
- 单文件最大 10MB（`BANK_IMPORT_MAX_BYTES`，仅本接口生效），超出返回 `413 FILE_TOO_LARGE`；空文件 `400 EMPTY_FILE`；缺少文件字段 `400 FILE_REQUIRED`。
- 每个用户默认每 10 分钟最多 20 次解析尝试（固定策略，见 `backend/app/limits.py`），超出返回 `429 RATE_LIMITED` 与 `Retry-After`。
- Excel 数字单元格转成字符串（整数不带 `.0`，布尔值为 `TRUE`/`FALSE`，日期为 ISO 字符串）；单元格内 Tab/换行折叠为空格并去首尾空白。空表头自动补为 `列N`，重复表头按不区分大小写追加 `_2`、`_3`…。其余校验与 `PUT /api/banks/{uuid}/questions` 一致：1–12 列、1–1000 道题、表头 1–20 字、每格 1–120 字且非空，不合法返回 `400 VALIDATION_ERROR` 或 `422 FILE_PARSE_FAILED`。
- 上传文件仅写入临时目录，解析后（成功或失败）在返回前删除；服务端不保存文件、不落库。解析在独立子进程中执行，有 CPU/内存/文件大小/墙钟超时限制，不执行 Excel 公式、宏或外部链接，不触发 PDF 内嵌 JavaScript、打开动作、表单或附件。超时返回 `422 IMPORT_TIMEOUT`。

成功响应 `200`：

```json
{
  "format": "xlsx",
  "row_count": 2,
  "columns": [
    { "key": "col_9f2a1b3c", "header": "姓名" },
    { "key": "col_1a2b3c4d", "header": "金额" }
  ],
  "questions": [
    { "values": ["张三", "1250.50"] },
    { "values": ["李四", "0.99"] }
  ]
}
```

前端用返回的 `columns` 与 `questions` 填入新建表单供预览、修改，再按 `POST /api/banks` + `PUT /api/banks/{uuid}/questions` 正常保存。

### GET `/api/banks/{uuid}`

需登录。可见性：创建者 / 管理员可见全部；其他人仅可见 `approved + public`；否则 `404 BANK_NOT_FOUND`。

### PUT `/api/banks/{uuid}`

仅创建者。`name`、`description` 只能在状态为 `ready` 或 `rejected` 时修改（否则 `409 BANK_LOCKED`）；若题库正被报名中或进行中的比赛使用，内容修改返回 `409 BANK_IN_USE`。`visibility` 可随时单独修改，不触发重新审核，也不会改变审核状态。设为私有后自动取消管理员指定的比赛套题标记；若题库正被报名中或进行中的比赛使用，返回 `409 BANK_IN_USE`。列定义与题目内容必须通过 `PUT /api/banks/{uuid}/questions` 一并替换（见下）。

### DELETE `/api/banks/{uuid}`

创建者或管理员。已有练习记录保留（`bank_id` 置空，`bank_name`、所选列表头与逐题目标快照保留）。如果该题库正被 `open` 或 `running` 的比赛使用，返回 `409 BANK_IN_USE`，需先取消/结束相关比赛。管理员删除他人题库会记入管理日志。响应 `{ "ok": true }`。

### PUT `/api/banks/{uuid}/questions`

仅创建者，且状态为 `ready` / `rejected`；若题库正被报名中或进行中的比赛使用，返回 `409 BANK_IN_USE`。整体替换列定义与题目，事务内完成。请求：

```json
{
  "columns": [
    { "key": "col_9f2a1b3c", "header": "姓名" },
    { "key": "col_1a2b3c4d", "header": "证件号码" },
    { "key": "col_5e6f7a8b", "header": "账号" },
    { "key": "col_7c8d9e0f", "header": "金额" }
  ],
  "questions": [
    { "values": ["张三", "11010119900307651X", "000123", "1250.50"] },
    { "values": ["李四", "001234567890123456", "62220001", "0.99"] }
  ]
}
```

规则：1–1000 道，允许重复，`seq` 按数组顺序从 1 重排。

- `columns` 必填，必须为 1–12 个 `{key?, header}` 对象；表头去首尾空白后 1–20 字、不能含 Tab/换行、不区分大小写不可重复；已有列 key 原样回传以保持稳定，缺省/新列由服务端生成，给出的 key 必须匹配 `^[A-Za-z][A-Za-z0-9_-]{0,31}$` 且唯一。
- 每行 `values` 必须是长度等于列数的字符串数组，按位置对应列；每格去首尾空白后 1–120 字，不能含 Tab/换行，其它内容（数字、字母、中文、内部空格、前导零、标点）原样保留，不限定身份证/账号/金额格式。
- `questions` 的每项必须是包含 `values` 数组的对象，不能直接传数组。
- 响应 `{ "bank": { ..., "columns": [...], "questions": [{seq, values, ...}] } }`。

### POST `/api/banks/{uuid}/submit`

仅创建者。`ready` / `rejected` → `pending`，清空 `reject_reason`；至少 1 道题（否则 `409 EMPTY_BANK`）。

### POST `/api/banks/{uuid}/withdraw`

仅创建者。`pending` → `ready`；`approved` → `ready`（下架，立即对其他用户不可用）。若题库正被进行中或报名中的比赛使用，返回 `409 BANK_IN_USE`。

状态机：

```text
ready --submit--> pending --approve--> approved --withdraw--> ready
                     |--reject--> rejected --submit--> pending
```

---

## 3. 练习

### 题目对象（练习/预览返回）

```json
{ "seq": 1, "values": ["张三", "11010119900307651X", "1250.50"] }
```

`values` 只包含本次 `columns` 选中列的值，顺序与 `columns` 一致。

### POST `/api/practice/sessions`

需登录。请求：`{ "bank_uuid": "…", "column_keys": ["col_9f2a1b3c", "col_7c8d9e0f"] }`。`column_keys` 可选，**省略即全选**题库的所有列；显式提供时必须是非空、无重复且都属于该题库的 key 数组（否则 `400 VALIDATION_ERROR`）。服务端按题库列顺序保存/返回所选子集。

- 创建者可以对自己任意审核状态（`ready`/`pending`/`approved`/`rejected`）、任意可见性的题库开始计分练习；其他用户只能练习 `approved + public` 题库，未审核或私有题库对其不可见（`404`），已公开但未审核时不能练习。比赛的可选套题为管理员指定的 `approved + public` 题库，或创建者自己的题库（含私有题库，任意审核状态）；参赛者通过已加入的比赛开始答题时，可以作答创建者的私有套题，但不能在题库接口中查看或普通练习它。
- 服务端在创建时把所选列的 `{key, header}` 快照到 `answer_sessions.columns`，并把每道题对应列的目标值快照到 `session_questions.target_values`，之后题库被修改/删除不影响本次判定。
- 响应 `201`：

```json
{
  "session": {
    "uuid": "…", "bank_uuid": "…", "bank_name": "柜面业务录入",
    "columns": [ { "key": "col_9f2a1b3c", "header": "姓名" }, { "key": "col_7c8d9e0f", "header": "金额" } ],
    "total_cells": 6, "counted_cells": 0, "completed_cells": 0, "correct_cells": 0, "wrong_cells": 0,
    "score": 0, "raw_score": 0, "accuracy": 0.0, "overall_accuracy": 0.0, "completion_rate": 0.0, "speed_cpm": 0, "total_chars": 0,
    "weighted_speed_cpm": 0.0, "speed_factor": 0.0,
    "thresholds_met": true, "min_speed_cpm": null, "min_accuracy": null, "min_completion_rate": null,
    "duration_ms": 0, "status": "in_progress", "competition": null,
    "timing_started_at": null, "server_elapsed_ms": null,
    "checkpoint_seq": 0, "checkpoint_hash": "",
    "auto_submitted": false,
    "show_error_hints": true, "allow_answer_revision": false,
    "started_at": "…", "finished_at": null, "created_at": "…"
  },
  "columns": [ { "key": "…", "header": "姓名" }, { "key": "…", "header": "金额" } ],
  "questions": [ { "seq": 1, "values": ["张三", "1250.50"] } ]
}
```

- session 对象包含 `auto_submitted`：`true` 表示该次比赛答题在倒计时结束时由服务端强制提交（普通练习和普通提交为 `false`）。比赛 session 的嵌套 `competition` 快照包含 `countdown_seconds`（0 为不限时）与 `deadline_at`（该参赛者的个人 UTC ISO 截止时间，仅在本人首次 `shown` 后出现，否则 `null`）。
- **预览**：请求 `{ "bank_uuid": "…", "preview": true, "column_keys": [...]? }`。创建者（或管理员）可预览任意状态题库，其他用户可预览所有公开且已通过的题库；返回 `{ "preview": true, "bank": {...}, "columns": [...], "questions": [...] }`，**不创建 session、不计分、不入库**。预览同样支持按列筛选、默认全选。

### POST `/api/practice/sessions/{uuid}/shown`

仅会话本人，题目已加载并可见时由前端确认。首次成功确认时服务端把当前收包时间写入 `timing_started_at`，开始官方计时；同一会话重复调用是幂等的，不会重置起点。未开始或已结束/失效的会话返回 `409`；已结束会话为 `SESSION_FINISHED`。比赛还需所属比赛仍为 `running`、未超过本人的 `deadline_at` 且参赛记录仍为 `in_progress`（超过个人倒计时后返回 `409 COMPETITION_FINISHED`）。成功返回 `200 { "session": { ... } }`，其中包含 `timing_started_at`、`server_elapsed_ms`、`checkpoint_seq`、`checkpoint_hash`。

### POST `/api/practice/sessions/{uuid}/checkpoints`

仅会话本人，用于分段确认当前作答进度，须在 `shown` 之后调用。请求：

```json
{
  "seq": 1,
  "prev_hash": "",
  "snapshot": {
    "entries": [
      { "seq": 1, "inputs": ["张三", "1250.50"], "elapsed_ms": 1500 }
    ],
    "draft": { "seq": 2, "inputs": ["李四", ""] }
  }
}
```

- `seq` 为正整数，首次为 1；`prev_hash` 为上一个已确认分段的 `hash`（首次为空串）。新分段必须严格等于当前 `checkpoint_seq + 1` 且 `prev_hash` 等于当前 `checkpoint_hash`，否则 `409 CHECKPOINT_OUT_OF_ORDER`。
- `snapshot.entries` 为已完成行（可省略尚未完成的行），每项 `seq` 必须在本次题目中且不重复；`inputs` 必须与所选列数等长（`400 VALIDATION_ERROR` / `INVALID_SEQ` / `DUPLICATE_SEQ`）；`elapsed_ms` 可空或 0–24h 整数，仅作展示。`draft` 为当前正在输入的行（`seq` 与等长 `inputs`）或 `null`。
- 服务端按 `seq` 排序及固定字段顺序规范化快照，计算 SHA-256 链式摘要，并记录收到的服务端时间、字符数与已完成行数；分段账本不额外保存明文，但 session 会保留最新一份规范化快照（含当前草稿）用于限时比赛到点强制提交。若重复发送当前链头 `seq` 且规范化内容一致，返回原回执且不新增记录；同一 `seq` 内容不一致返回 `409 CHECKPOINT_CONFLICT`。已结束/失效或尚未开始计时的会话分别返回 `409 SESSION_FINISHED` / `TIMING_NOT_STARTED`；比赛已到 `deadline_at` 时返回 `409 COMPETITION_FINISHED`（宽限期只接受 `finish`，拒绝新的进度确认）。
- 成功返回 `200 { "ack": { "seq", "hash", "received_at", "char_count", "row_count", "server_elapsed_ms" } }`。幂等重试保持 `seq/hash/received_at/char_count/row_count` 不变，`server_elapsed_ms` 为本次响应对应的当前服务器用时。

### POST `/api/practice/sessions/{uuid}/finish`

仅本人可提交（管理员也不能代交，`403 FORBIDDEN`）。须先 `shown`，否则 `409 TIMING_NOT_STARTED`。被接受的提交是幂等的：同一会话再次调用时直接返回已记录的完成结果，不重新计分、不修改答案、不追加分段；非 `in_progress`（已放弃/失效）返回 `409 SESSION_FINISHED`。比赛 session 还要求所属比赛仍为 `running`（否则 `409 COMPETITION_FINISHED`）且对应的参赛记录仍为 `in_progress`（否则 `SESSION_NOT_ACTIVE`）；创建者手动结束比赛时，所有进行中的比赛 session 立即置为 `abandoned`，之后提交被拒绝。限时比赛到达 `deadline_at` 后仍有一个 2 秒宽限期：期间到达的 finish 按正常提交计分但 `duration_ms` 封顶到从 `timing_started_at` 到 `deadline_at` 的时长；约 2 秒宽限期满由服务端强制提交，之后才到达的 finish 幂等返回服务端已强制提交的结果（`auto_submitted=true`），不会用迟到答案重新计分。

```json
{
  "answers": [
    { "seq": 1, "inputs": ["张三", "1250.50"], "elapsed_ms": 1500 },
    { "seq": 2, "inputs": ["李四", "0.99"], "elapsed_ms": 900 }
  ],
  "checkpoint": {
    "seq": 3,
    "prev_hash": "上一个分段确认返回的hash",
    "snapshot": {
      "entries": [
        { "seq": 1, "inputs": ["张三", "1250.50"], "elapsed_ms": 1500 },
        { "seq": 2, "inputs": ["李四", "0.99"], "elapsed_ms": 900 }
      ],
      "draft": null
    }
  }
}
```

- `seq` 不能重复（`400 DUPLICATE_SEQ`）、必须在本次题目中（`400 INVALID_SEQ`）。
- 每题的 `inputs` 必须是与该 session 已选列数等长的字符串数组（`400 VALIDATION_ERROR`）；缺省/空串按未匹配（留空）处理，不做字符过滤或大小写/空白规范化。**输入长度不限**：超长或任意文本都可提交，但按严格比较该格判错；所有输入仅通过 SQLAlchemy 参数绑定写入/比较，不拼入 SQL。每个单元格独立严格比较（`"1250.5"` ≠ `"1250.50"`，`"张三"` ≠ `"张三 "`），`fields_correct` 逐格标记对错；`fields_in_scope` 表示从开头到最后一个非空输入所在格的位置，也就是正确率分母范围。末尾若只是目标的正确开头（未输完）则视为未完成、不计入正确率与完成度；未输完但已含错误的输入正常计入并判错。未完成后缀在练习与比赛中统一不计入正确率。
- `elapsed_ms` 可空或 0–24h 整数，仅作展示，超过服务端测得总用时会被截断。
- 客户端上报的用时字段不参与计时；正式用时始终以服务端收包为准。
- 计时：`timing_started_at` 为首次 `shown` 的服务端收包时间；`duration_ms = max(0, now - timing_started_at)`。若 `finish` 之前最近一次服务端确认的分段已包含与最终 `answers` 完全相同的行集合与输入（`seq`/`inputs` 一致且 `draft=null`），`now` 取该分段的 `received_at`，否则取首次被接受的 `finish` 收包时间；这样提交请求卡住或重试不会把网络/处理延迟计入用户用时。客户端时钟与上报用时都不参与正式计时；分段 `server_elapsed_ms` 可用于前端显示校准。
- `checkpoint` 是终结确认分段，必须推进当前链（`seq = checkpoint_seq + 1`、`prev_hash = checkpoint_hash`），`draft` 必须为 `null`，且 `entries` 的行集合与每行 `inputs` 必须与 `answers` 完全一致（服务端强制提交时则使用 session 上最新快照的已完成行及当前草稿，自动追加终结分段并置 `auto_submitted=true`）；序号/前置哈希不符返回 `409 CHECKPOINT_OUT_OF_ORDER`，草稿非空返回 `400 VALIDATION_ERROR`，内容不一致返回 `409 CHECKPOINT_MISMATCH`。校验通过后答案与终结分段在同一事务提交，任一失败不改变答案或链头。
- 计分（净正确工作量，满分 100）：练习与比赛使用同一公式 `score = raw_score = round(100 × (1 − e^(−weighted_speed_cpm/800)), 1)`（`backend/app/services/scoring.py`），比赛再经阈值门控。只有完全正确的格贡献字符数与加权单位；错误、空白和未完成格均贡献 0。
- **正确率（计分范围与阈值诊断）**：`counted_cells` 是从开头到最后一个非空输入所在格（含）的计分项数，之后未完成格不计入分母（中间留空、错误仍计入并判错）；若最后一个非空输入只是目标的正确开头且未输完，则视为未完成、不进入计分范围且不计入完成度，未输完但已含错误时仍计入并判错；练习与比赛、限时与否统一使用同一规则。`correct_cells` 是其中正确格数，`wrong_cells = counted_cells - correct_cells`，`accuracy = round(correct_cells / counted_cells, 4)`。`overall_accuracy = round(correct_cells / total_cells, 4)` 表示全题正确率，仅用于展示。
- **净工作量、速度与速度系数**：只有与目标严格相等的格才计入 `total_chars`（目标非空白 Unicode 字符数）和 `weighted_units`（目标字符难度加权单位：数字与标点 6、小写字母 7、大写字母与符号 9、汉字等其他文字 14、其余字符 7，空白 0）；错误、空白和未完成格为 0。`speed_cpm = round(total_chars × 60000 / duration_ms)` 是正确输入的非空白字符/分钟，`weighted_speed_cpm = round(weighted_units × 60000 / duration_ms, 1)` 是净加权速度，`speed_factor = round(1 − e^(−weighted_speed_cpm/800), 4)`。`duration_ms<=0` 时速度为 0、`speed_factor=0`。加权速度超过合理上限 `MAX_WEIGHTED_SPEED_CPM=6000` 时 `speed_plausible=false`、`speed_factor=0`（不能靠毫秒级提交拿到接近满分）；该字段为 `false` 时比赛阈值也不视为通过。

- **完成度**：`completed_cells` 是输入格中含有非空白内容的计分格数（不含被忽略的末尾未输完正确前缀），空格（含全空白）不计；`completion_rate = round(completed_cells / total_cells, 4)`，其中 `total_cells` 是题目行数 × 比赛所选列数。完成度用于展示及比赛阈值判断。
- **比赛阈值**：仅比赛 session 应用。速度合理（`speed_plausible != false`）且 `speed_cpm >= min_speed_cpm`、`accuracy >= min_accuracy`、`completion_rate >= min_completion_rate` 时 `thresholds_met=true`、`score=raw_score`；否则 `thresholds_met=false`、`score=0`，`raw_score` 保留（净正确工作量公式算出的 0–100 原始分）。阈值比较的是未加权的 `speed_cpm`、`accuracy` 与 `completion_rate`。普通练习 `thresholds_met` 恒为 `true`、`score=raw_score`。
- 响应 `200 { "session": { ..., "status": "finished", "finished_at": "…", "weighted_speed_cpm", "speed_plausible", "speed_factor", "overall_accuracy", "answers": [ { "seq", "target_values": [...], "input_values": [...] | null, "fields_correct": [bool...], "fields_in_scope": [bool...], "elapsed_ms", "answered" } ] } }`；`session.columns` 同样是本次使用的列快照。未作答的题目 `input_values=null`、`answered=false`，仍返回完整的 `fields_correct=false` 与按全局最后输入位置计算的 `fields_in_scope`（这些未完成后缀不计入正确率分母；位于它们之前的留空格仍判错）。

### POST `/api/practice/sessions/{uuid}/cancel`

需登录且仅本人可取消（管理员也不能代取消）。仅未完成的**普通练习**可取消：成功 `200 { "ok": true }`，服务端删除该 session 及其答案，不保留历史记录，并释放未完成练习配额。已完成的练习 `409 SESSION_FINISHED`；比赛答题 `409 COMPETITION_SESSION`（比赛答题应结束提交，不能取消）。

每个 session 对象还返回 `show_error_hints` 与 `allow_answer_revision`（最终生效的策略）：比赛覆盖值为 `true`/`false` 时直接采用；否则取当前用户的个人偏好（`show_error_hints` 默认 `true`，`allow_answer_revision` 默认 `true`）。

### GET `/api/practice/sessions?status=&page=&page_size=`

个人历史（只含自己的记录，含进行中、已完成与已放弃的会话；已取消的会话不存在），按开始时间倒序。每项为 session 字段；若属于比赛则 `competition` 为 `{uuid,title,status,show_error_hints,allow_answer_revision,countdown_seconds,deadline_at}`，其中 `deadline_at` 是该次答题的个人截止时间。

### GET `/api/practice/sessions/{uuid}`

本人或管理员。响应 `{ "session": { ..., "user": {...}, "answers": [...] }, "checkpoints": [ { "seq", "received_at", "content_hash", "char_count", "row_count" } ] }`，分段按 `seq` 升序。不存在或无权查看统一 `404`（管理员可查看任意用户，用于比赛成绩明细）。进行中的会话还返回 `server_elapsed_ms`（未 `shown` 时为 `null`）、`checkpoint_seq` 与 `checkpoint_hash`；所有 session 返回 `auto_submitted` 表示是否由倒计时到期强制提交。

### GET `/api/practice/stats/me?recent=5`

个人汇总（仅统计 `finished`）：

```json
{
  "session_count": 2, "total_questions": 6, "total_correct": 4,
  "avg_score": 42.5, "avg_accuracy": 0.75, "best_score": 58.3,
  "avg_speed_cpm": 234.5,
  "recent": [ { "uuid": "…", "bank_name": "…", "score": 58.3, "...": "session 字段" } ]
}
```

`total_questions` 按题目行数统计，`total_correct` 按正确单元格数统计；`recent` 中每个 session 的计数同样为单元格数。汇总统计仅统计 `finished`；`recent` 会优先放入当前用户的 `in_progress` 会话（最多 `recent` 条），剩余名额再用 `finished` 会话按开始时间倒序补满，确保退出后的练习总能从首页重新进入。

---

## 4. 比赛模式

比赛对象始终包含 `creator`；详情另含 `bank`、`is_creator`、`my_participant`、`leaderboard`：

```json
{
  "uuid": "…", "title": "周三擂台赛", "description": "…",
  "status": "draft | open | running | finished",
  "visibility": "public | private",
  "join_code": "2GUA2KA7",
  "min_speed_cpm": 100, "min_accuracy": 0.5, "min_completion_rate": 0.8,
  "show_error_hints": null, "allow_answer_revision": null,
  "countdown_seconds": 600,
  "columns": [ { "key": "col_9f2a1b3c", "header": "姓名" }, { "key": "col_7c8d9e0f", "header": "金额" } ],
  "bank_uuid": "…", "bank_name": "柜面业务录入",
  "participant_count": 2,
  "creator": { "uuid": "…", "nickname": "…", "username": "…", "branch": "…" },
  "is_creator": true,
  "my_participant": null,
  "started_at": null, "finished_at": null, "created_at": "…", "updated_at": "…"
}
```

> 注意：`min_accuracy` 与 `min_completion_rate` 都是 0–1 的小数（`0.5` 表示 50%，`0.8` 表示 80%），前端以百分比输入后转换为小数提交。`visibility=public` 的比赛显示在列表且可直接加入；`visibility=private` 的比赛不在未参加者的列表中显示，但创建者、管理员及已加入的参赛者仍可见。`join_code` 仅对比赛创建者和管理员返回真实值，其他用户的列表/详情中为 `null`；公开比赛只能直接加入，私有比赛必须提交邀请码加入。`show_error_hints` 为 `null` 表示跟随各参赛者个人偏好，`true`/`false` 表示创建者强制开启/关闭比赛答题时的错误单元格提示，覆盖个人设置；`allow_answer_revision` 同样是三态，`null` 跟随个人，`true`/`false` 强制允许/禁止比赛答题时退回修改已提交的题目。`countdown_seconds` 为 0 表示不限时，否则是 1–86400 的整数秒，是每位参赛者的限时；比赛对象本身不含房级截止时间。个人截止时间在 session 的嵌套 `competition.deadline_at` 中返回，等于该 session 的 `timing_started_at + countdown_seconds`（首次 `shown` 前为 `null`）。限时与其它设置一样仅在 `draft`/`open` 可改，开始后锁定；前端设置单位为分钟并换算为秒。

`my_participant`（未加入为 `null`）：

```json
{
  "status": "joined | in_progress | finished | abandoned",
  "session_uuid": null,
  "score": null, "raw_score": null, "speed_cpm": null, "accuracy": null, "overall_accuracy": null,
  "weighted_speed_cpm": null, "speed_factor": null,
  "duration_ms": null, "counted_cells": null, "correct_cells": null, "total_cells": null,
  "joined_at": "…", "finished_at": null
}
```

### GET `/api/competitions/sets`

需登录。返回 `{ "items": [ {题库字段 + owner} ] }`：当前用户可选的比赛套题，即已通过审核、`public` 且被管理员指定为比赛套题的题库，加上当前用户自己创建的全部有题目的题库（含私有、已就绪等任意审核状态）。空题库不返回。

### POST `/api/competitions`

需登录，任何用户都可以创建（每位用户最多 100 场，`MAX_COMPETITIONS_PER_USER` 可配置，超出 `429 QUOTA_EXCEEDED`）。请求：

```json
{ "title": "周三擂台赛", "description": "可选", "bank_uuid": "…", "visibility": "public", "min_speed_cpm": 100, "min_accuracy": 0.5, "min_completion_rate": 0.8, "column_keys": ["col_9f2a1b3c", "col_7c8d9e0f"], "show_error_hints": null, "allow_answer_revision": null, "countdown_seconds": 600 }
```

- `title` 1–80 字；`description` ≤500；必须选择一个可用的比赛套题（管理员指定且 `approved + public` 的套题，或创建者自己的有题目的题库，私有题库无需审核；否则 `409 BANK_NOT_AVAILABLE` / `EMPTY_BANK`）。`visibility` 可选 `public`（默认，公开：列表可见且可直接加入）或 `private`（私有：未参加者列表不可见，仅能凭邀请码加入），其他值 `400 VALIDATION_ERROR`；`draft`/`open` 阶段可修改，开始后锁定。
- `min_speed_cpm` 整数 0–30000（字符/分钟），缺省 0；`min_accuracy` 0–1 小数（`0.5` = 50%），缺省 0；`min_completion_rate` 0–1 小数（`0.8` = 80%），缺省且默认 **0.8**，0 表示不限制。低于任一阈值则有效得分 0、`raw_score` 保留。
- `column_keys` 可选，省略即全选题库所有列，默认全选；显式提供时必须是该套题的非空、无重复 key 数组（否则 `400 VALIDATION_ERROR`）。服务端保存为有序的 `columns` 快照，之后同一比赛的所有参赛者都只使用这组列。
- `show_error_hints` 可选，缺省/`null` 表示跟随参赛者个人偏好；`true`/`false` 为比赛级覆盖，必须是布尔值或 `null`（其他类型 `400 VALIDATION_ERROR`）。
- `allow_answer_revision` 可选，缺省/`null` 表示跟随参赛者个人偏好；`true`/`false` 为比赛级覆盖，必须是布尔值或 `null`（其他类型 `400 VALIDATION_ERROR`）。
- `countdown_seconds` 可选，缺省 0（不限时）或 1–86400 的整数秒（超出范围/非整数 `400 VALIDATION_ERROR`）；更新响应同样接受该字段，开始后修改返回 `409 COMPETITION_LOCKED`。
- 响应 `201 { "competition": {...详情} }`，初始 `draft`，生成唯一 `join_code`。

### GET `/api/competitions?scope=all|mine|joined&page=&page_size=`

需登录。`all`：全部非草稿比赛，其中私有比赛仅对创建者、管理员和已加入的参赛者显示（其他用户不可见，但已参加者仍可在此看到）；`mine`：我创建的全部（含草稿）；`joined`：我参加的全部（含已加入的私有比赛）。返回分页列表，每项含 `is_creator`、`my_participant`、`creator`、`visibility`。

### GET `/api/competitions/{uuid}`

需登录。草稿仅创建者/管理员可见，其他状态所有登录用户可见；不可见 `404 COMPETITION_NOT_FOUND`。响应 `{ "competition": { ..., "bank": {...}, "is_creator": bool, "my_participant": {...}|null, "leaderboard": [...] } }`。非创建者/非管理员拿到的 `join_code` 为 `null`。

### GET `/api/competitions/{uuid}/ws`（WebSocket）

需登录，并携带同源或受信 `FRONTEND_ORIGINS` 的 `Origin`；握手阶段校验 Session 与比赛可见性，失败返回 401/403/404，不会升级为 WebSocket。连接建立后服务端持续发送 JSON 文本消息：

- 初始消息和比赛每次变化后：`{ "type": "competition", "competition": { ...与 GET /api/competitions/{uuid} 相同的详情，按当前连接用户生成 } }`。加入、编辑、发布、开始、开始答题、提交比赛答题、结束、删除等写操作提交后都会触发推送；邀请码仍按查看者身份隐藏。
- 比赛被删除或对当前用户不再可见：`{ "type": "competition_removed", "uuid": "…" }`，随后服务端关闭连接（4404）。
- 服务端每 25 秒发送 ping；连接关闭码 4401 表示连接期间用户身份失效（含改密/重置密码/禁用导致的版本变化），1011 表示服务端暂时不可用，4429 表示 WebSocket 连接数超过限制（每用户默认 4、全局默认 32，可配置）。客户端只需接收，无需发送业务消息；断线后先重新拉取详情再重连。

实现：Flask-Sock + Redis Pub/Sub 广播（`backend/app/infra/realtime.py` 的 `CompetitionHub`）。写操作提交后向比赛频道发布只包含比赛 uuid 的轻量通知；每个 worker 的监听线程收到后唤醒本进程的 WebSocket，接收端在独立应用上下文中按自己的用户身份重新查询详情，因此不会把创建者才可见的邀请码发给其他用户。每个订阅记录 `user_id`，改密/重置/禁用时向该用户频道发布撤回通知，使任意 worker 上的相关订阅收到 `revoked` 事件；快照同时校验 `session_version`。前端只维持一条 WebSocket，重连期间用 REST 补齐状态。

### PUT `/api/competitions/{uuid}`

仅创建者，仅 `draft` / `open`（否则 `409 COMPETITION_LOCKED` 或 `403`）。可改 `title`、`description`、`min_speed_cpm`、`min_accuracy`、`min_completion_rate`、`bank_uuid`、`column_keys`、`show_error_hints`、`allow_answer_revision`，不要修改 `status`。省略 `column_keys` 时保留已有的列选择；如果更换了 `bank_uuid` 且未提供 `column_keys`，则默认选用新套题的全部列。`show_error_hints` 与 `allow_answer_revision` 均可传 `null`/`true`/`false`，省略时保留原值。响应 `{ "competition": {...} }`。

### DELETE `/api/competitions/{uuid}`

创建者或管理员；`running` 状态不可删除（`409 COMPETITION_LOCKED`）。删除时保留参赛者的练习历史（`answer_sessions.competition_id` 置空）。响应 `{ "ok": true }`。

### POST `/api/competitions/{uuid}/publish`

仅创建者；`draft → open`。发布**不会**自动把创建者加入参赛者，创建者默认只主持；如需参赛，创建者需主动加入：公开比赛可直接加入，私有比赛需凭邀请码加入。其他状态 `409 INVALID_STATUS`。响应 `{ "competition": {...} }`。

### POST `/api/competitions/join`

需登录，请求 `{ "code": "2GUA2KA7" }`（大小写不敏感）。仅私有比赛可凭邀请码加入；公开比赛应使用下方的直接加入接口（传入公开比赛邀请码返回 `400 VALIDATION_ERROR`）。邀请码无效或草稿不可见 `404 COMPETITION_NOT_FOUND`；非 `open` 状态 `409 COMPETITION_NOT_OPEN`。成功返回 `{ "competition": {...} }` 且当前用户成为参赛者（加入后不重复报名）。同一 IP + 同一用户每 15 分钟最多 30 次邀请码尝试（`JOIN_CODE_FAILURE_LIMIT` / `JOIN_CODE_FAILURE_WINDOW_SECONDS` 可配置），失败尝试计入，成功加入会释放本次尝试，超出 `429 RATE_LIMITED` 并带 `Retry-After`。

### POST `/api/competitions/{uuid}/join`

需登录。公开且处于 `open` 的比赛可直接加入，无需邀请码；成功返回 `{ "competition": {...} }`。私有比赛返回 `403 INVITE_CODE_REQUIRED`（须使用上方的邀请码接口）；非 `open` 返回 `409 COMPETITION_NOT_OPEN`；不可见/草稿返回 `404 COMPETITION_NOT_FOUND`。已加入的同一用户再次调用不会重复报名。

### POST `/api/competitions/{uuid}/start`

仅创建者；仅 `open → running`，至少 1 名参赛者（否则 `409 NO_PARTICIPANTS`）；要求套题仍可用，且比赛所选列在套题中仍然存在（否则 `409 BANK_NOT_AVAILABLE`）。

### POST `/api/competitions/{uuid}/finish`

仅创建者；仅 `running → finished`。手动结束是主持人的主动终止：结束所有 `in_progress` 参赛者的 session（状态置 `abandoned`，其 participant 也置 `abandoned`），之后不可再开始/提交。限时比赛到点由服务端调度器/请求路径自动结束时则不走“放弃”语义：按各 session 最新快照强制提交并计分（`auto_submitted=true`），比赛 `finished_at` 记为 `deadline_at`。比赛创建/修改/删除/加入/发布/开始/结束/开始答题与提交由同一把 Redis 分布式可重入锁（对所有 worker/实例生效）串行化，并在锁内刷新数据库状态；对象已被并发删除时返回 404。

### POST `/api/competitions/{uuid}/sessions`

需登录；比赛 `running`、当前用户已加入且从未开始过（`participant.session_id` 为空）；套题与所选列必须仍可用。开始比赛后没有房级截止时间，晚到的参赛者开始答题时从首次 `shown` 取得完整的个人限时。成功 `201 { "session": {...}, "columns": [...], "questions": [...] }`，创建一次计分 session，按比赛创建者选定的列快照题目目标并快照阈值（`min_speed_cpm` / `min_accuracy` / `min_completion_rate`）。重复开始 `409 ALREADY_PARTICIPATED`，未加入 `403 NOT_PARTICIPANT`，比赛不在进行中 `409 COMPETITION_NOT_RUNNING`。

### 参赛者状态与排行榜

- `joined`：已加入未开始答题；`in_progress`：答题中（`session_uuid` 指向自己的 session）；`finished`：已提交（含倒计时到点由服务端强制提交，其 session `auto_submitted=true`）；`abandoned`：创建者手动结束比赛时尚未提交。无论是否限时，全员均已完赛或放弃时房间自动结束（不限时比赛在最后一名参赛者提交时检查并结束）；仅已加入但未开始的人不会消耗时限，并会使房间保持开放直到其开始或创建者手动结束。
- `leaderboard` 是数组，每项为 participant 字段 + `user`（`uuid,username,nickname,branch`）+ 完赛者的 `rank`（从 1 开始）。排序：所有 `finished` 在前，依次按 `score` 降序、`speed_cpm` 降序、`accuracy` 降序、`duration_ms` 升序；其他状态排后、`rank` 为空。
- 未达阈值的完赛者：`score=0`、`raw_score` 保留未计门槛的净正确工作量分（0–100）、`thresholds_met` 记录在 session 中。比赛 `accuracy` 与练习一致：计分项截至最后一个非空输入所在格，之后未完成格不计入分母（末尾未输完的正确前缀同样不计分、不计完成度，含错误的未输完输入判错）；速度异常（`speed_plausible=false`）或完成度不足也判为未达阈值；`speed_cpm` 用时由服务端计时。participant / leaderboard 另返回 `completed_cells`、`completion_rate` 与 `overall_accuracy`。达到阈值时 `score=raw_score`。

---

## 5. 管理员与审核员

用户角色分三种：`user`（普通用户）、`reviewer`（审核员）、`admin`（管理员）。

- 题库审核接口（`GET /api/admin/banks`、`GET /api/admin/banks/{uuid}`、`POST /api/admin/banks/{uuid}/review`、`PATCH /api/admin/banks/{uuid}/competition-set`）需 `role=admin` 或 `role=reviewer`，否则 `403 FORBIDDEN`。
- 用户管理接口（`/api/admin/users*`）与管理日志接口（`/api/admin/audit-logs`）仅 `role=admin` 可访问，审核员 `403 FORBIDDEN`。

### GET `/api/admin/banks?status=&page=&page_size=`

审核/管理列表，含 `owner`、`question_count`、`is_competition_set`。`status` 可为 `ready|pending|approved|rejected`，省略表示全部。

### GET `/api/admin/banks/{uuid}`

审核详情，含全部题目、创建者与审核信息。

### POST `/api/admin/banks/{uuid}/review`

仅 `pending` 题库可审核，否则 `409 INVALID_STATUS`。

```json
{ "action": "approve" }
{ "action": "reject", "reason": "存在非数字字符" }
```

`reject` 时 `reason` 必填（非空，≤500 字），否则 `400 REASON_REQUIRED` / `VALIDATION_ERROR`。

### PATCH `/api/admin/banks/{uuid}/competition-set`

管理员或审核员指定/取消比赛套题：

```json
{ "is_competition_set": true }
```

- 值必须为布尔（`400 VALIDATION_ERROR`）。
- 设为 `true` 时题库必须 `approved + public`，否则 `409 BANK_NOT_AVAILABLE`；取消指定无此限制，但题库仍被 `open`/`running` 比赛使用时返回 `409 BANK_IN_USE`。
- 响应 `{ "bank": { ..., "is_competition_set": true, "questions": [...] } }`。

### GET `/api/admin/users?q=&page=&page_size=`

用户列表；`q` 可按用户名 / 昵称模糊搜索，`%`、`_` 按字面量匹配（自动转义）而非通配符。

### PATCH `/api/admin/users/{uuid}`

```json
{ "role": "reviewer", "is_active": true }
```

字段均可选但至少一个；`role` 只能是 `user`、`reviewer` 或 `admin`。不能修改当前登录管理员自己的角色或禁用自己（`409 SELF_MODIFICATION`）；至少保留一名可用管理员（审核员不计入管理员人数）。

### POST `/api/admin/users/{uuid}/reset-password`

管理员为指定用户设置新的登录密码：`{ "new_password": "至少8位" }`（8–128 位，否则 `400 VALIDATION_ERROR`）。成功 `200 { "ok": true }`，会递增目标用户 `session_version`，立即吊销其所有旧会话/旧 remember Cookie/比赛 WebSocket，并写入 `user.reset_password` 管理日志（不记录密码明文）。管理员禁用（或重新启用）用户也会递增版本使旧 Cookie 永久失效。

### POST `/api/admin/users/{uuid}/clear-limits`

管理员清除指定用户的受控状态记录（当前为 Redis 限流状态，仅清除当前 `REDIS_KEY_PREFIX` 命名空间下的对应窗口）：登录失败（`login:<ip>:<username>` 及其 IP 维度 `login-ip:<ip>`）、修改密码失败（`change-password:<user id>`）、邀请码尝试（`join-code:<ip>:<user id>`）。成功返回 `200 { "ok": true, "cleared": N }`，并写入 `user.clear_limits` 管理日志；账号被禁用（`is_active=false`）等持久状态不由此接口修改。

### GET `/api/admin/audit-logs?action=&target_type=&page=&page_size=`

管理员查看管理日志，按时间倒序分页。`action` 可为 `user.update`、`user.reset_password`、`user.clear_limits`、`bank.review`、`bank.delete`、`competition_set.update`；`target_type` 可为 `user`、`bank`。每项字段：`id`、`action`、`target_type`、`target_uuid`、`detail`、`ip`、`created_at`、`actor`（`uuid`/`username`/`nickname`，用户已删除时为 `null`）。管理日志记录管理员对用户角色/状态、密码重置、题库审核/删除、比赛套题指定的关键操作；普通用户接口调用不属于管理日志。

---

## 6. 实现说明

比赛详情的实时更新通过 `WS /api/competitions/{uuid}/ws`（Flask-Sock）推送，不轮询。判分逻辑集中在纯函数 `backend/app/services/scoring.py`，比赛服务在 `backend/app/services/competition/`（lifecycle / participation / deadlines / queries / core）。

安全实现补充：

- 登录、注册、邀请码等使用 Redis 滑动窗口限流器（`backend/app/infra/rate_limit.py`）：原子预留/释放/清理均由 Lua 脚本在 Redis 内完成，所有 worker 共享计数；键带 TTL，窗口过期自动清理。WebSocket 通知通过 Redis Pub/Sub 跨 worker 广播；连接数用 Redis 有序集合按全局/每用户上限原子预留，连接凭租约续期。`scripts/start.sh` 默认启动 Gunicorn **`WORKERS=2` 个 gthread worker + 每 worker 多线程**（`THREADS`，默认 64），可水平扩展；每个打开的 WebSocket 占用一个线程。
- CORS：仅对 `/api` 响应且 Origin 同源或在 `FRONTEND_ORIGINS` 中时返回精确的 `Access-Control-Allow-Origin` 与 `Access-Control-Allow-Credentials: true`；预检允许 `Content-Type`、`Accept`，`Vary: Origin`，错误响应同样携带 CORS 头。Flask 只提供 `/api` 与比赛 WebSocket，不带 SPA/静态资源路由（`/`、`/banks`、`/static/...` 均为 404）。
- 比赛创建/修改/删除/加入/发布/开始/结束/开始答题与提交共用 Redis 分布式可重入锁 `competition`，并在锁内刷新数据库状态，关闭跨 worker/实例的并发状态转换与删除竞态窗口；普通练习创建/完成/取消用 `practice` 锁（锁顺序：比赛→练习），题库写操作用 `bank` 锁，管理员用户/最后管理员校验用 `admin-users` 锁，配额检查与创建在同一把锁内。锁使用唯一 owner token + Lua 比较删除，支持同线程重入和租约超时自动释放。
- 会话版本：`User.get_id()` 返回 `用户ID:session_version`，`user_loader` 拒绝无版本段、版本不匹配或禁用账号。改密/重置密码/禁用递增版本并刷新当前会话（改密自身）；`CompetitionHub` 通过 Redis 用户频道按 `user_id` 撤回所有 worker 上的 WebSocket，快照复核版本；WS 每用户最多 4 个（`WS_MAX_CONNECTIONS_PER_USER`）、全局最多 32 个（`WS_MAX_CONNECTIONS_TOTAL`，跨 worker 共享），超限关闭码 4429。
- 反向代理：`TRUSTED_PROXY_HOPS` 默认 0（不信任 `X-Forwarded-*`）；仅在可信 Nginx 等代理后用该变量设置层数，Werkzeug `ProxyFix` 会重写请求的 remote_addr/scheme/host，使限流与审计使用真实客户端 IP。限流器的预留/释放是原子操作并定期清理过期键。用户名统一转小写（大小写不敏感）。Origin 校验比较完整 `scheme://host[:port]` 而不是只比较 netloc。
- 限时比赛：`countdown_seconds` 从每位参赛者自己的首次 `shown` 起算，个人截止时间为 `timing_started_at + countdown_seconds`；开始比赛不会开始计时。每个 worker 的后台调度线程默认每 1 秒尝试一个短租约 Redis 锁，只有获得锁的 worker 执行到点检查；宽限期默认 2 秒（固定策略，见 `backend/app/limits.py`）。到期强制提交与正常 finish 共用同一计分函数；强制提交的用时为 `min(now - timing_started_at, deadline_at - timing_started_at)`，仅该参赛者 `auto_submitted=true`。其他已开始或尚未开始的参赛者不受影响。任一参赛者被强制提交或全员完成导致房间结束时广播 WebSocket 快照。宽限期外该参赛者的 shown/checkpoints 返回 `409 COMPETITION_FINISHED`，finish 先触发强制提交再幂等返回已提交结果；尚未开始的参赛者仍可开始并得到完整限时。测试模式不启动守护线程，测试直接调用 `enforce_due_competitions(now)`。
- `duration_ms` 以首次 `shown` 的服务端收包时间为起点，终点优先取服务端已确认且内容与最终答案一致的完成分段收包时间，否则取首次被接受的 `finish` 服务端收包时间（限时比赛到达截止时间时封顶）；分段确认使用链式摘要和服务端收包时间线；提交输入不限长度，错误/超长格按严格相等判错；练习与比赛统一以截至最后一个非空输入所在格的计分项为正确率分母（末尾未输完的正确前缀不计分、不计完成度，含错误的未输完输入判错）；速度、加权单位只统计正确格，加权速度超过合理上限时速度系数归零。
- 普通练习未完成会话可通过取消接口删除，取消不计入历史与统计；比赛答题不能取消，但可退出后继续。
- 每个用户最多 10 个未完成练习（超时普通练习自动置为 `abandoned` 释放额度）、最多 5000 条练习记录（`MAX_ACTIVE_SESSIONS` / `MAX_SESSIONS_PER_USER` / `STALE_SESSION_HOURS` 可配置）。
