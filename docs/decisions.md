# 关键实现说明

## 认证与权限

- Flask-Login + 签名 Session Cookie（`HttpOnly`、`SameSite=Lax`，`SESSION_COOKIE_SECURE` 可配置；记住登录 Cookie 跟随 Secure，30 天）；密码使用 Werkzeug 哈希。
- `SECRET_KEY` 无开发默认值，`create_app` 拒绝缺失/占位/低强度密钥（至少 32 位且字符种类足够）；统一从环境变量读取，Docker Compose 由根目录 `.env` 提供，手动部署由 `backend/.env` 或 Shell 提供，不再自动生成或写入数据卷。
- `user_loader` 校验 Session/remember Cookie 中的 `用户ID:session_version`：禁用账号、版本不匹配或缺少版本段时一律返回 `None`。改密/重置密码/禁用账号会递增 `session_version`，立即吊销旧会话、旧记住 Cookie 与该用户的比赛 WebSocket；用户自己改密后用新版本刷新当前登录态。
- 管理员不能修改自己的角色或禁用自己，系统始终保留至少一名可用管理员；首个管理员由 CLI 创建。
- 不可见资源统一返回 404；可见但无操作权限返回 403；练习提交仅允许本人。
- 登录失败、注册、邀请码、修改密码的当前密码校验使用 Redis 滑动窗口限流（429 + `Retry-After`）；Redis Lua 脚本以 `try_reserve` 原子预留、成功后可 `release`，按服务端 Redis 时间裁剪过期成员并为 key 设置 TTL，防跨 worker 竞态和内存增长；不存在的用户名也执行一次密码哈希，降低时序枚举差异。
- 用户可凭当前密码修改密码；管理员可重置任意用户密码，均只存哈希。用户名统一按小写保存与查询（不区分大小写）。用户名/密码错误与管理员操作不记录敏感明文。用户可通过 `PATCH /api/auth/preferences` 更新 `show_error_hints`（控制答题过程中是否即时标红错误单元格）与 `allow_answer_revision`（控制普通练习中是否允许退回修改已提交的题目），两者均为用户个人偏好。
- 修改类 API 和 WebSocket 握手校验完整 `Origin`（协议+主机+端口；同源或 `FRONTEND_ORIGINS`），所有 API 响应附加 CSP、`X-Frame-Options`、`nosniff`、`Referrer-Policy`、`Permissions-Policy`；HTTPS 时附加 HSTS。CORS 只对同源/受信前端的 `/api` 响应返回精确来源与 `Access-Control-Allow-Credentials: true`。反代部署可设 `TRUSTED_PROXY_HOPS` 启用 `ProxyFix`，默认不信任转发头。
- 邀请码仅比赛创建者与管理员可见（`to_dict` 默认隐藏）；私有比赛只能凭邀请码加入，公开比赛可通过 `POST /api/competitions/{uuid}/join` 直接加入。

## 数据模型

- `question_banks.columns`：JSON 数组 `[{key, header}]`，顺序即显示与录入顺序。应用层不预置默认列，`columns` 必填；表头 1–20 字、不区分大小写唯一、不能含 Tab/换行；题目 1–12 列。
- `questions.values`：与 `columns` 按位置对齐的字符串数组。每格 1–120 字、不能含 Tab/换行；严格字符串比较，保留前导零、内部空格、小数末尾零与大小写。
- `columns[].key`：可由客户端提供（`^[A-Za-z][A-Za-z0-9_-]{0,31}$`），不提供则由服务端生成 `col_<8位hex>`；编辑时前端回传已有 key 以保持稳定。
- `answer_sessions.columns` 与 `session_questions.target_values`：开始 session 时快照所选列的 `{key, header}` 和对应题目目标值；`input_values` 为 `NULL` 表示未作答。`session_questions` 不保存整行对错字段，单元格对错与汇总指标在读取/汇总时按目标值实时计算。题库删除或修改后历史仍可读。
- `competitions.columns`：创建者选定的列子集，默认全部；开始答题时按这些 key 从当前套题中取列并生成 session 快照。
- 时间存 naive UTC，接口输出 `...Z` 结尾的 ISO8601。
- 数据库固定为 PostgreSQL（psycopg 3 驱动，`DATABASE_URL` 必填且须以 `postgresql+psycopg://` 开头）。SQLAlchemy 连接池启用 `pool_pre_ping`，池大小为固定值（常驻 10 / 溢出 20，gthread 线程较多时避免排队）。
- 迁移基线：`backend/migrations/versions/0001_initial.py` 是 PostgreSQL 唯一基线（`revision = 0001_initial`、`down_revision = None`），由当前完整模型直接生成。
- 题库表不因计分调整而重新设计：`question_banks.columns` 只负责列的分类/表头/顺序，`questions.values` 仍按位置保存字符串；正确判定与加权速度只依赖每个单元格目标值，无需额外表或列。
- `audit_logs`：记录 actor（用户删除时 SET NULL）、action、target_type/uuid、detail(JSON)、ip、created_at；管理员修改用户角色/状态、重置密码、题库审核/管理员删除、比赛套题指定会写入。

## 前后端分离与实时比赛

- Flask 只提供 `/api` 与比赛 WebSocket（`static_folder=None`），不带 SPA 静态托管或 `backend/app/static`；前端独立构建并在静态主机、Nginx 或 CDN 上部署，history 路由回退到 `index.html`。
- 前端 API 地址由 `VITE_API_BASE_URL` 决定（默认 `/api`）：Axios `baseURL` 与 WebSocket URL 共用 `frontend/src/api/client.js` 的 `apiUrl`/`websocketUrl`；同源反向代理保持相对路径，独立 API 主机使用绝对 HTTP(S) 地址并自动转为 WS(S)。`withCredentials: true` 以携带 Session Cookie。
- 后端 `FRONTEND_ORIGINS` 同时控制 CORS、CSRF Origin 校验和 WebSocket 握手白名单；跨站独立部署需 HTTPS + `SESSION_COOKIE_SAMESITE=None` + `SESSION_COOKIE_SECURE=true`。
- 比赛实时更新由 `backend/app/infra/realtime.py` 的 Redis Pub/Sub `CompetitionHub` + Flask-Sock 实现。写操作提交后发布只含比赛 uuid 的轻量通知；每个 worker 的监听线程收到比赛频道通知后唤醒本进程订阅的 WebSocket，由 WebSocket 线程在独立应用上下文/数据库连接中按当前连接用户重新查询比赛详情（不缓存共享 ORM 对象，不泄露创建者邀请码），发送 `{type:"competition", competition}`；删除/不可见发送 `{type:"competition_removed"}` 并关闭 4404。订阅先于初始快照建立以避免漏通知。连接上限每用户最多 4 个、全局最多 32 个（`WS_MAX_CONNECTIONS_PER_USER` / `WS_MAX_CONNECTIONS_TOTAL`）由 Redis 有序集合跨 worker 原子计数，连接以 30 秒租约自动续期/过期（`WS_CONNECTION_LEASE_SECONDS`），超限以 4429 关闭；改密/重置/禁用时通过 Redis 用户频道发布撤销消息，任意 worker 上的相关 socket 以 4401 关闭，并在每次快照时复核 `session_version`。
- 前端比赛详情只维持一条 WebSocket；断线采用指数退避（1/2/4/8 秒，上限 8 秒）重连，每次重连前先用 REST 同步详情；离开页面或切换比赛时清理 socket 与定时器。`PracticeView` 的 interval 仅驱动界面计时。
- Gunicorn 以 gthread 多 worker + 多线程运行（`scripts/start.sh`，`WORKERS` 默认 2、`THREADS` 默认 64）；每个打开的 WebSocket 占用线程。限流、服务锁、WebSocket 广播/连接计数、调度器选主全部由同一 Redis 承载，多个 worker/实例可水平扩展。
- Docker Compose 一键部署由 `postgres`（PostgreSQL 17，数据卷 `entry-arena-postgres-data`）、`redis`（Redis 7，AOF 持久化、`noeviction`，数据卷 `entry-arena-redis-data`）、`backend` 与 `frontend` 组成：Nginx 提供构建后的 SPA 并使用 `try_files` 回退到 `index.html`，同源代理 `/api/` 与 WebSocket（保留原始 Host/端口）；后端 8000 不发布到宿主机，等待 postgres 与 redis 健康检查通过后启动。Compose 通过 `TRUSTED_PROXY_HOPS=1` 配合 Nginx 转发的 `X-Forwarded-For/Proto/Host`。后端 `DATABASE_URL` 指向 `postgres:5432`、`REDIS_URL` 指向 `redis:6379/0`；`SECRET_KEY` 由根目录 `.env` 通过环境变量注入后端；入口脚本每次启动执行迁移、在无管理员时初始化管理员（`ADMIN_PASSWORD` 缺省则随机打印），可选创建示例题库。后端默认 `WORKERS=2` 个 gthread worker，对外暴露 8080 而不是 80。

## 业务规则

- 题库（显示名：`ready` 已就绪，`pending` 审核中，`approved` 已通过，`rejected` 已驳回）：`ready → pending → approved`；`pending → rejected → pending`；`pending/approved → ready`。仅 `ready`/`rejected` 可编辑；提交至少 1 道题。管理员可将 `approved + public` 题库指定为比赛套题；此外创建者自己的任意有题目的题库（含私有、已就绪）可直接选作自己创建的比赛的套题，参赛者仅能通过该比赛作答，不能查看题库本身。正被 `open`/`running` 比赛使用的题库内容不可修改（`BANK_IN_USE`）。
- `PUT /api/banks/{uuid}/questions` 同时要求 `columns` 与 `questions`，整体替换并事务提交；题目只能是对象数组 `{values: [...]}`。
- 练习选列：`column_keys` 省略即全选；显式提供必须非空、无重复、属于该题库，服务端按题库列顺序保存。
- 练习判对：每个单元格独立严格比较；每格返回 `fields_correct` 与 `fields_in_scope`。
- 练习生命周期：未完成练习可通过 `POST /api/practice/sessions/{uuid}/cancel` 取消（仅本人、仅普通练习）；服务端删除 session 及其答案，不保留历史、不占统计并释放未完成配额。比赛 session 禁止取消（409 `COMPETITION_SESSION`）。`stats.recent` 先返回至多 `recent` 条 `in_progress` 会话，再用 `finished` 会话按开始时间倒序补满；其余统计仍仅算 `finished`，因此退出后可从首页/历史重新进入。
- 计分（净正确工作量）：整次作答得到 0–100 分，练习与比赛使用同一公式 `raw_score = round(100 × (1 − e^(−weighted_speed_cpm/800)), 1)`。只有完全正确的格贡献工作量：`total_chars` 是正确格目标内容的非空白字符数，`weighted_units` 是正确格按字符难度加权的单位之和（数字与标点 6、小写字母 7、大写字母与符号 9、汉字等其他文字 14、其余字符 7，空白 0）；错误、空白和未完成格均为 0。`weighted_speed_cpm = round(weighted_units × 60000 / duration_ms, 1)`，`speed_cpm = round(total_chars × 60000 / duration_ms)`，`speed_factor = round(1 − e^(−weighted_speed_cpm/800), 4)`；`duration_ms<=0` 或 `weighted_speed_cpm > 6000` 时为 0（后者 `speed_plausible=false`，防止毫秒级脚本提交接近满分）。`accuracy = round(correct_cells / counted_cells, 4)` 与 `counted_cells` 规则保留作阈值/诊断：计分项从开头截至最后一个非空白输入所在格（之后未完成格不计入；末尾若只是正确开头且未输完，则视为未完成、不计分也不计完成度，未输完但已含错误则计入并判错；中间留空/错误仍计入并判错），练习与比赛、限时与否统一；`wrong_cells = counted_cells - correct_cells`，`fields_in_scope` 标出计入格。`completion_rate = completed_cells / total_cells`、`overall_accuracy = correct_cells / total_cells` 仅展示或用于比赛阈值。结果/历史明细逐格只显示正确/错误/留空/未完成，结果页展示净工作量公式、速度系数、净加权速度、全题正确率与完成度。
- 计时与分段确认：题目可见后前端调用 `/shown`；服务端首次收到时写入 `timing_started_at`，重复调用幂等且不重置。官方 `duration_ms` 的起点为该值，终点优先取最近一次服务端确认且快照（`draft=null`）的 `seq`/`inputs` 与最终 `answers` 完全一致的分段收包时间（只比较答案内容，不比较仅作展示的逐行 `elapsed_ms`），否则取首次被接受的 `/finish` 服务端收包时间；客户端上报的用时字段不参与计时。前端在最后一格提交后先立即发送一次完整的已完成分段，再发送 `/finish`，因此 `finish` 卡住或重试不会继续拉长正式用时；若连该完成分段都未能在服务器落库（例如最后一格时已断网），端点收包前无法以不可信客户端时间回溯。前端定时将已答行与当前草稿提交至 `/checkpoints`；服务端校验 `seq = checkpoint_seq + 1`、`prev_hash = checkpoint_hash`，按规范化快照计算 SHA-256 链式摘要，记录收包时间、字符数与行数（账本本身不保存明文）；同时在 `answer_sessions.latest_snapshot` 保留最新一份规范化快照（含当前草稿），用于限时比赛到点的服务端强制提交。链头相同摘要的重试幂等返回原回执；同序号不同内容为 `CHECKPOINT_CONFLICT`，其他乱序为 `CHECKPOINT_OUT_OF_ORDER`。客户端持久化分段 outbox 与终结提交；409 时回取服务器状态、重新锚定显示用时并按服务器链头重建快照。`/finish` 同时提交 `answers` 与终结 `checkpoint`（必须推进链头、`draft=null`，行集合与输入和 `answers` 完全一致），服务端在同一事务校验并写入答案、终结回执和得分；任何失败不改变链头。首次完赛结果幂等返回；前端在最后一格提交后仍冻结本地显示与编辑，但正式用时始终以服务器收包为准。
- 错误提示：user 的 `show_error_hints` 默认开启；competition 的 `show_error_hints` 为三态（`null` 跟随个人、`true`/`false` 强制覆盖）；`AnswerSession.to_dict()` 返回最终生效值，并同时返回嵌套 `competition.show_error_hints` 供前端判断。比赛设置仅在 `draft`/`open` 可改，开始后锁定；普通练习与比赛 session 的 `cancelled` 不适用——普通练习直接删除记录。
- 退回修改：user 的 `allow_answer_revision` 默认开启；competition 的同名字段为三态（`null` 跟随个人、`true`/`false` 强制覆盖）；`AnswerSession.to_dict()` 以同样方式返回最终生效值及嵌套 `competition.allow_answer_revision`。开启后，前端在已完成题目行把题号做成按钮，点击后把该行重新载入当前输入区（从已保存的 `entries[seq]` 回填），按 Enter 保存回 `entries[seq]` 并按新输入重新计分（本地即时汇总，最终以 `/finish` 提交的答案列表为准），然后回到正常答题；取消则保留原答案。`PracticeView` 在开始编辑前把下一待答题行当前已输入的 `currentValues` 与 `activeField` 暂存为 `draftBeforeEdit`，取消或保存编辑后由 `currentSeq` watcher 恢复该草稿（含光标位置），避免修改已完成行时清空下一行已输入内容；若所有题均已作答则无待答行，保存后回到正常答题而不触发自动结束。关闭时无修改入口，提交后仅显示结果。`editingSeq` 在刷新后不恢复（本地缓存只存 entries）；答案仍只在 `/finish` 时提交服务端，限制在前端执行。
- 比赛：状态 `draft → open → running → finished`；`competitions.visibility` 为 `public`（默认）或 `private`，创建/更新仅接受这两个值，`draft`/`open` 可改，开始后锁定。可选套题为管理员指定的 `approved + public` 题库或创建者自己的有题目的题库（含私有、已就绪等任意审核状态）；套题资格按比赛创建者判定，而不是按参赛者判定。`list_competitions` 的 `all` 对非管理员仅返回公开非草稿比赛或本人创建/已参加的比赛，因此私有比赛不会出现在未参加者的列表，但创建者、管理员与已加入的参赛者始终可见；`mine`/`joined` 不按可见性过滤。仅 `open` 可加入：公开比赛可使用 `POST /api/competitions/{uuid}/join` 直接加入，无需邀请码；私有比赛直接加入返回 `403 INVITE_CODE_REQUIRED`，必须用 `POST /api/competitions/join` 提交邀请码。发布时创建者默认只主持、不自动参赛，如需参赛须主动加入；仅创建者可修改、发布、开始、结束；每位参赛者一次答题机会；结束时将未提交者及其进行中 session 置为 `abandoned`，之后不可再提交（409）。创建、修改、删除、加入、发布、开始、结束、开始答题/提交均由同一把 Redis 分布式可重入锁 `competition` 串行化（跨 worker/实例），并在锁内刷新对象状态（对象已被并发删除时返回 404）；普通练习的创建/完成/取消由 `practice` 锁串行化，锁顺序固定为 `competition`→`practice`，题库写操作与管理员用户写操作分别用 `bank` / `admin-users` 锁。
- 限时比赛与自动强制提交：`competitions.countdown_seconds`（默认 0 不限时，1–86400 整数秒，仅 `draft`/`open` 可改）是每位参赛者的限时，不是房级倒计时。个人 `deadline_at = timing_started_at + countdown_seconds` 在 session 的嵌套 competition 中返回，仅本人首次 `shown` 后出现。开始比赛只把状态改为 `running` 并记录 `started_at`，不会启动任何人的计时。每个 worker 的 `app/infra/scheduler.py` 调度线程默认每秒尝试一个短租约 Redis 锁，只有选中的 worker 调用 `enforce_due_competitions()`，在 `competition_guard` 内逐个检查 `in_progress` 且已 `shown` 的参赛者；仅在本人 `deadline_at + 2 秒宽限期` 后，用该 session 的 `latest_snapshot`（最后一次成功分段确认的规范化已完成行与草稿）经 `force_finish_session_locked` 计分并追加终结分段（`auto_submitted=true`），用时封顶为该人的 `countdown_seconds`；其他参赛者不受影响。个人到点时只终结该答题，房间仍 `running`，有变化就发布 WebSocket 通知。所有已加入参赛者均为 finished/abandoned 时自动结束房间（`finished_at=now`），不限时比赛同样如此：其 finish 请求在最后一名参赛者提交后立即调用该检查并结束，不依赖调度线程；仅 `joined` 未开始者不算已提交，会保持房间开放，由创建者手动结束并置为 abandoned。宽限期内到达的正常 finish 仍按最终载荷计分，但用时封顶到个人 `deadline_at - timing_started_at`（包括每题 elapsed）；宽限期外该参赛者的 shown/checkpoints 返回 `409 COMPETITION_FINISHED`，finish 会先触发强制结算再幂等返回结果；从未开始者仍可开始并获得完整时长。手动结束时未提交者置为 abandoned。失败时回滚并保持调度线程运行；测试模式不启动线程，直接调用服务函数。前端创建/编辑表单以分钟输入并转秒；答题页 header 按 session 的个人 `deadline_at` 显示剩余时间（≤30秒红色），归零时自动提交当前含草稿的进度并显示 `auto_submitted` 提示；比赛详情页显示“每人限时”，不显示房级倒计时；列表显示每人限时。store 的 `_reconcile` 对 `COMPETITION_FINISHED` 先 GET session：已完成则直接展示结果，仍 in_progress 则 250ms 后重试而非进入永久 syncError。
- 比赛阈值：`thresholds_met = speed_plausible && speed_cpm >= min_speed_cpm && accuracy >= min_accuracy && completion_rate >= min_completion_rate`（速度比较净正确输入的非空白字符/分钟；正确率使用计分范围；完成度 = 已填写非空白内容的格数 ÷ 比赛总格数）。最低完成度默认 80%，仅比赛启用，练习不受影响。原始分就是净正确工作量分，未达任一阈值 `score = 0`，`raw_score` 保留未计门槛的 0–100 原始分；达到阈值时 `score = raw_score`。阈值是资格门槛。阈值在开始 session 时快照。
- 排行榜：仅 `finished` 有 `rank`，依次按 `score` 降序、`speed_cpm` 降序、`accuracy` 降序、`duration_ms` 升序；未完成者排后。
- 计数与关联加载：题库 `question_count` 与比赛 `participant_count` 使用 SQLAlchemy `column_property`（关联 `COUNT(*)` 子查询），不把整份题目/参赛者集合 `selectin` 进内存只为取长度；题库、比赛、练习、日志等列表的 `creator`/`owner`/`user`/`session`/`actor` 关联使用 `selectinload` 批量加载，消除 N+1；比赛列表的“当前用户是否已参加”使用一次 `IN` 查询。`CompetitionParticipant.copy_scoring_from_session()` 统一复制 11 个计分字段，避免逐处手写字段赋值导致漂移。`answer_sessions(user_id, status, started_at)` 复合索引与 `session_questions(question_id)` 索引包含在 `0001_initial` 基线中。
- 删除题库时解除练习/比赛引用但保留快照；但正被 `open`/`running` 比赛使用的题库不能被删除、撤回或取消套题资格（409 `BANK_IN_USE`）。删除已结束比赛时解除 session 引用，练习历史仍保留。
- 配额：每用户最多 20 个题库、100 场比赛、10 个未完成练习、5000 条练习记录；超过 24 小时未完成的普通练习自动 `abandoned` 释放额度（比赛 session 由比赛结束统一处理）。配额检查与创建在同一把进程锁内完成，最后一名管理员校验也在管理员用户锁内完成；配置集中在 `backend/app/limits.py`（环境相关配置在 `backend/app/config.py`）。
- 任意输入（含超长文本）都可提交并按严格相等判分：错误或超长格按严格比较判错，速度计入的字符数与权重每格按目标值封顶，既保留可提交性也防止用长垃圾文本刷速度。所有输入通过 SQLAlchemy 参数绑定存取，不拼接 SQL；非法 `NaN/Infinity` 在解析 JSON 时拒绝，分页 page 上限 100000。
- 题库文件导入（`POST /api/banks/import`）：仅解析并返回预览数据，不写数据库；上传先流式写入随机临时目录（服务端固定文件名，不使用用户文件名作路径），在 `finally` 中 `rmtree` 清理，成功/失败/超时都不残留。格式按魔数识别并与扩展名比对（PDF / .xlsx / .xlsm）；PDF 解析器复制自 `Tools/pdf_table_extractor.py`（移除 pandas 导出，改用 `filetype="pdf"`、限制 100 页/1000 行）。Excel 用 `openpyxl(read_only=True, data_only=True, keep_links=False, keep_vba=False)`，不计算公式、不加载宏或外部链接；打开前检查 ZIP：拒绝加密条目、超过 2048 个条目或解压后超过 64MB 的容器；依赖 `defusedxml`。所有解析在独立子进程 `app.services.bank_import.worker` 中执行，最小化环境变量（不传 SECRET_KEY/DATABASE_URL），设置 CPU 20s、地址空间 768MB、禁止写文件、fd 上限，父进程 30s 墙钟超时并 `killpg`。PDF 内嵌 JS/Launch/附件/表单不会被触发，Excel 公式不会求值。解析结果再经 `clean_columns` / `clean_question_values` 校验（1–12 列、1–1000 题、表头/单元格长度）；空表头补 `列N`、重复表头加 `_2`。上传接口单独把 `request.max_content_length` 提到 10MB+multipart 余量并流式计数，其它接口仍是全局 2MB JSON 限制；每用户 20 次/10 分钟限流；Nginx 对 `/api/banks/import` 设 11m 且关闭请求缓冲。
- 后端目录按职责分层：`app/__init__.py` 只保留应用工厂与扩展/蓝图/CLI 装配；统一 JSON 错误处理放 `app/errors.py`，浏览器安全策略（Origin、CORS、安全头）放 `app/security.py`。题库文件导入整体归入 `app/services/bank_import/`：`service.py` 负责上传编排与校验，`parsers.py` 为无 Flask 依赖的纯解析器，`worker.py` 为受限子进程入口，`pdf_table_extractor.py` 为 PDF 提取器；HTTP 上传路由仍留在 `app/api/banks.py`，服务层不依赖具体蓝图。
- 服务层按领域拆包：`app/services/practice/`（core / checkpoints / sessions / finish / finalize / queries）、`app/services/competition/`（core / queries / lifecycle / participation / deadlines）、`app/services/bank/`（core / queries / lifecycle / questions / moderation）；管理员用户管理逻辑集中在 `app/services/user_admin_service.py`，路由只做鉴权、解析参数和序列化。共享/基础设施模块分别放在 `app/services/bank_columns.py`、`app/errors.py` 和 `app/infra/`（rate_limit / realtime / scheduler）。

## 前端

- 状态：`authStore` 管理登录态，`practiceStore` 管理当前练习的列、题目、输入、结果与计时；其余页面用局部状态。
- 题库编辑：`BankFormView` 以动态表头输入和 TSV 文本录入题目，校验列数、表头与单元格长度；新增时先创建题库再提交列与题目。新建页提供「手动输入 / 文件上传」两种方式；上传模式支持选择或拖拽 PDF/.xlsx/.xlsm（前端预检扩展名、空文件、≤10MB），调用 `POST /api/banks/import` 解析后把返回的 `columns`/`questions` 填入同一表单供预览修改，再按原流程保存；解析中禁用保存与模式切换，失败信息内联显示。
- 题库列表：`GET /api/banks?scope=all` 返回所有 `approved + public` 题库及当前用户拥有的全部题库，页面按所有者决定是否显示编辑/删除等管理操作；其他用户的公开题库可预览（预览不创建 session）。创建者可在列表直接切换可见性：`PUT /api/banks/{uuid}` 的纯 `visibility` 变更允许在任意审核状态执行，不改变审核状态；设为私有会取消比赛套题标记，若被报名中/进行中的比赛使用则 `409 BANK_IN_USE`。题目内容仍在提交审核后锁定。
- 选列：`ColumnPicker.vue` 接收列定义和已选 key，提供全选/清空和已选计数；父组件校验至少 1 列。
- 练习：动态渲染目标列与输入列，按列顺序 Enter 提交整行；输入缓存于 `localStorage`（按 session），刷新或退出后从服务端快照与本地缓存恢复。答题页提供「退出」（保留进度，可从首页进行中记录继续）与「取消练习」（确认后删除未完成记录）；输入框不限 `maxlength`，超长值仍可提交并由服务端判错；结果页按 `fields_in_scope` 区分对、错与未完成，并展示净正确工作量得分公式、速度系数与净加权速度。错误单元格标红/标绿仅在生效的 `showErrorHints` 开启时显示，关闭后完成行保持中性色，结果页仍可查看明细。
- 比赛：列表/创建/编辑/详情页；创建者选择套题、列、公开/私有、阈值、错误项提示策略、退回修改策略（均支持跟随个人/强制开启/强制关闭）以及倒计时（分钟，0 为不限时）；列表显示每场限时，详情页显示每人限时；详情页显示策略、公开范围及公开/私有加入按钮，并在开始答题确认提示中说明，创建者可在 `draft`/`open` 阶段修改；列表对「报名中」的公开比赛提供「直接加入」，私有比赛仍通过邀请码加入；详情页通过 `/api/competitions/{uuid}/ws` 实时刷新，连接状态在标题下显示「实时更新已连接 / 实时连接中… / 实时连接重连中…」；非创建者/管理员不显示邀请码。比赛结果的「返回比赛」与普通练习结果的「返回题库」互斥显示，避免重复导航。
- 账号：「个人中心」页包含个人资料、偏好设置（开关错误单元格提示与「练习时允许退回修改已提交的题目」）和修改密码三个区域，均以内联卡片表单呈现；管理员用户页可重置用户密码；管理导航新增「日志」页（筛选操作类型/对象、分页查看管理日志）。
- 消息通知：`notify.js` 维护 `toasts` 与定时器，`dismissToast(id)` 移除提示并清理定时器；`App.vue` 右上角每个 toast 增加关闭按钮（`aria-label="关闭消息"`），仍保留自动消失。
- Axios 拦截器统一处理 401 与错误提示；路由守卫区分登录态与管理员页面。

## 命名约定（2026-12 重构后）

- 领域对象：一次练习/比赛作答会话统一用 session 词根 —— `AnswerSession`/`answer_sessions`、`SessionQuestion`/`session_questions`、`SessionCheckpoint`/`session_checkpoints`；前端用 `startSession`、`completeSession`、`hasActiveSession` 等标识符，`reconnectAttempts` 表示重试次数。
- 计数单位：`*_cells` 是作答单元格数，`*_rows` 是题目行数；`counted_cells` 是计入正确率分母的计分项数（截至最后一个非空输入所在格；末尾未输完的正确前缀除外），`fields_in_scope` 标出哪些格子在计分范围内；练习与比赛统一使用该规则。
- 动作/查询：可空查找 `find_*`；找不到即 404 的 `require_*`；校验器 `_require_*`；只有调用方已持 `competition_guard` 才可调用的 `_*_locked`（模块私有约定）；写入/标记 `mark_*`；不可恢复地丢弃 `discard_*`；请求/状态动作使用完整动词组（`mark_session_shown`、`requestFinish`）。
- 布尔值用 `is_/has_/can_*` 前缀，时间值以 `_ms` 结尾（`questionStartPerfMs` 特别表示 `performance.now()` 单调时钟，`retryAtMs` 表示 `Date.now()` 时间戳），速度以 `_cpm` 结尾，比例以 `_ratio`（0–1）结尾，百分比以 `_percent` 结尾。
- API 字段命名：`total_cells/counted_cells/correct_cells/wrong_cells/thresholds_met`、`fields_in_scope`；约束名统一为 `uq_session_*` 并包含在基线中。
- 静态检查：`frontend` 提供 `npm run lint`（ESLint + eslint-plugin-vue），覆盖模板未定义属性等构建阶段发现不了的绑定错误；命名改动后同时运行 lint、build 与后端 pytest。

## 验证

- 前端：`cd frontend && npm run lint && npm run build`（ESLint 9 + eslint-plugin-vue 10，`vue/no-undef-properties: error` 检查模板绑定；本轮据此发现并补齐了 ProfileView 拆分后漏声明的两个 flag）。
- 后端测试：先设置 `TEST_DATABASE_URL` 指向专用 PostgreSQL 测试库（每个用例会 drop/create 全部表），再 `cd backend && uv run pytest -q`；另含迁移链升降级、表/列/索引与模型一致性的冒烟测试，题库列表不加载题目行且计数正确的列计数、比赛列表与排行榜查询数不随参赛人数增长、计分字段整体复制。覆盖认证/限流/改密、管理员重置密码/搜索转义/审计日志、题库审核与严格载荷、按列练习与历史快照、退出后继续/取消练习/最近记录、任意与超长输入的判错及注入安全、错误提示偏好/比赛覆盖、退回修改偏好/比赛覆盖、比赛邀请码隐私与规则、`shown` 服务端计时、分段确认的幂等回执/哈希链/冲突乱序/终结一致性与级联、配额/过期清理/竞态回归、计分纯函数及 CLI 初始化；覆盖 `/api/competitions` 蓝图前缀与无 SPA 托管、CORS 凭证预检/Origin 校验，以及真实 WebSocket 握手鉴权、个人化消息、比赛全过程广播和删除通知；计分用例覆盖单元格严格判定、净正确工作量公式（正确格才计权重，0–100；同用时更多正确工作得分更高）、计分范围（空白间隔与结尾未完成格）、字符权重与速度系数、超长输入和阈值门控（保留 `raw_score`）；并覆盖比赛公开直接加入、私有列表隐藏/已参加可见及邀请码限制；覆盖会话版本/记住 Cookie 吊销、缺少版本段 Cookie 拒绝、禁用后重新启用不会复活旧会话、用户名大小写、可信代理转发头、Origin 协议校验、限流预留/释放/清理、preview 严格布尔校验和 WebSocket 连接上限/按用户吊销。
- Python 依赖统一由 uv 管理：`backend/pyproject.toml` 声明运行时依赖（`[project].dependencies`）与测试依赖（`[dependency-groups].dev`），`backend/uv.lock` 锁定完整解析结果；应用本体不打包安装（`[tool.uv] package = false`）。脚本用 `uv sync --locked`（生产加 `--no-dev`）并 `uv run` 执行 Flask/Gunicorn/pytest，Docker 构建阶段复制 `pyproject.toml` 与 `uv.lock` 后用官方 uv 镜像的 `uv sync --frozen --no-dev` 安装运行时依赖。
- 独立部署烟雾测试：前端静态站点（4173）与 Gunicorn API（8001，`FRONTEND_ORIGINS=http://127.0.0.1:4173`）不同源运行；浏览器登录、创建并发布比赛、页面显示 WebSocket 已连接，另一来源的参赛者通过 API 加入后，未刷新页面即自动显示新参赛者与 1 人排行榜（创建者默认不参赛），无控制台错误。
