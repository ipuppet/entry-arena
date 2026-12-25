# 录入竞技场（entry-arena）

业务录入练习与竞赛系统：Flask 后端 + Vue 3 前端 + PostgreSQL + Redis，前后端独立部署。支持自定义列题库、管理员审核、按列练习、练习历史、比赛模式（WebSocket 实时排行榜）与个人统计。

详细接口见 [docs/api.md](./docs/api.md)，关键实现说明见 [docs/decisions.md](./docs/decisions.md)。

## 功能

- **认证**：注册、登录、退出、登录后修改密码；用户名不区分大小写；修改/重置密码或禁用账号会立即吊销旧会话和 30 天记住登录 Cookie；角色分普通用户、审核员、管理员；管理员可启用/禁用、调整角色（含设为审核员）、重置用户密码，并可清除用户因登录失败、修改密码、邀请码尝试等被限流的受控状态。登录后可在「个人中心」修改昵称和支行（用户名暂不可修改）、调整偏好设置（错误单元格提示、退回修改）以及修改密码。登录/注册/邀请码/改密尝试有原子滑动窗口限流；支持 `TRUSTED_PROXY_HOPS` 适配可信反向代理。右上角消息弹窗支持手动关闭。
- **题库**：题库页展示所有公开题库和当前用户创建的题库；任何用户可创建题库（默认私有），自定义 1–12 列表头与每列内容，题库至少 1 道题；保存后无需审核即可由创建者本人练习，未审核题库仅创建者本人可练习；已就绪或已驳回时可编辑；公开题库或由管理员设为比赛套题需单独提交审核，可见性可由创建者切换；提交审核、撤回、删除（历史保留）。创建者自己的题库（含私有题库）无需审核即可选作自己创建的比赛的套题。新建题库时列编辑区为空，由创建者自行添加表头；新建时也可选择「文件上传」：支持 PDF（固定 7 列模板，复用 `Tools/pdf_table_extractor.py` 的解析逻辑）与 Excel（.xlsx / .xlsm，读取第一个有数据的工作表，首行为表头），单文件最大 10MB。上传文件只在临时目录短暂存在，解析后（无论成功失败）立即删除、不落库；解析结果仅返回前端预览/编辑，仍按普通流程保存。解析在受限子进程中运行：Excel 不计算公式、不加载宏/外部链接并校验 ZIP 容器防炸弹；PDF 不触发内嵌 JavaScript、打开动作或附件。
- **审核**：管理员或审核员审核待处理题库，可通过或填写原因驳回；可将已通过且公开的题库指定为比赛套题。审核员不能管理用户，也不能查看管理日志。关键管理操作记入管理日志（管理员在管理页面「日志」可查）。
- **练习**：从已通过题库开始，开始前勾选本次使用的列（默认全选、至少 1 列）；按顺序逐列、逐行录入，每个单元格独立判对（严格相等，保留前导零、内部空格与大小写）。普通练习一次使用同一题库。题目显示后前端发送 `shown` 确认，服务端以首次收到 `shown` 的时刻起算；答题中自动提交带前后哈希链的分段确认（含已完成行与当前草稿），服务端返回收包回执与当前服务器用时供前端校准显示；服务端在 session 上保留最新的规范化进度快照（含当前草稿），供限时比赛到点强制提交。最后一格提交时自动结束：前端先立即提交一份与最终答案完全一致的已完成分段，再提交终结分段；正式用时为服务端从首次 `shown` 到该已完成分段（或未收到时首次被接受的 `finish`）的收包时长，提交请求卡住/重试不额外扣速度。客户端上报的用时字段不被接受，答案与已确认进度由终结分段原子写入。提交失败时可幂等重试，中途退出保留进度并可继续；取消练习会删除本次未完成会话，不保存任何记录。
- **历史与统计**：保存本次所选列、目标值和输入内容快照；每个单元格独立判定对错（严格相等），整次作答按「净正确工作量」评分（满分 100）：`score = raw_score = round(100 × (1 − e^(−weighted_speed_cpm/800)), 1)`，练习与比赛使用同一公式（比赛再经阈值门控）。只有与目标严格相等的格才计入 `total_chars` / `weighted_units`；错误、空白和未完成格贡献 0。每个正确格按目标内容的字符难度计一次（数字/标点 6、小写字母 7、大写字母/符号 9、汉字等其他文字 14、其余字符 7 加权单位，空白不计）：`weighted_speed_cpm = weighted_units × 60000 / duration_ms`，`speed_factor = round(1 − e^(−weighted_speed_cpm/800), 4)`；`duration_ms<=0` 或 `weighted_speed_cpm > 6000` 时速度系数为 0（后者 `speed_plausible=false`）。`speed_cpm` 是正确输入的非空白字符/分钟。`accuracy = correct_cells / counted_cells`：计分项截至最后一个非空输入所在格，之后未完成格不计入分母（中间留空仍算错误）；若最后一个非空输入只是目标的正确开头（未输完），该格视为未完成，不计分、不计入正确率与完成度；若未输完但已含错误则正常计入并判错；练习与比赛、限时与否统一使用同一规则。`completion_rate = completed_cells / total_cells` 与 `overall_accuracy = correct_cells / total_cells` 用于查看进度/全题正确率；完成度另作比赛阈值。首页最近练习会优先显示进行中的会话，可直接继续。
- **比赛**：创建者选择管理员指定的套题或自己创建的题库（含私有题库）及比赛使用列（默认全选），设置公开或私有、最低净正确录入速度、最低正确率和最低完成度（默认 80%），以及错误单元格提示策略、退回修改策略（均为跟随参赛者个人偏好、强制允许或强制不允许，后两者覆盖个人设置）；低于任一阈值本次得分为 0，并保留原始分。完成度按已填写非空白内容的格数 ÷ 比赛总格数计算，是资格阈值；仅比赛启用三项阈值，普通练习不受阈值影响。参赛者可凭已加入的比赛使用创建者的私有题库作答，但不能在题库页查看或普通练习它；报名/进行期间该题库内容锁定。公开比赛显示在列表中可直接加入，无需邀请码；私有比赛不显示在未参加者的列表中（已参加的仍可见），需凭邀请码加入。流程为发布 → 加入 → 开始 → 每人一次答题 → 结束并查看排行榜。比赛答题使用同一套 `shown` 服务端收包计时、分段确认与终结提交协议；中途可退出后继续，但不能取消。比赛与普通练习使用同一套「净正确工作量」评分（仅正确格按目标字符难度贡献加权单位，错误、空白和未完成格贡献 0；未完成后缀在练习与比赛中统一不计入正确率，异常速度系数为 0）。创建/编辑时可设置每人限时（分钟，0 表示不限时，最长 24 小时），从每位参赛者的首次 `shown` 服务端确认时起算，开始后锁定。创建者点击「开始比赛」只开放比赛，不消耗任何人的答题时间；晚开始的人仍拥有完整限时。某人的限时归零（默认 2 秒宽限后）时，服务端后台调度只强制提交该参赛者的答题：成绩按服务器已确认的最新进度（含最后一次分段确认中的草稿）计分，正式用时封顶为从 `timing_started_at` 到其个人 `deadline_at` 的时长；在宽限期内到达的正常提交仍按最终答案计分，用时同样封顶。其他参赛者的计时不受影响。前端答题页显示本人剩余时间，归零时也会自动发起提交并显示“系统自动强制提交”的结果提示。比赛详情、报名和结束后的排行榜通过 WebSocket 实时刷新。

## 技术栈

- 后端：Python、Flask、Flask-SQLAlchemy、Flask-Migrate、Flask-Login、PostgreSQL（psycopg 3）、Redis（redis-py + hiredis）、Flask-Sock、Gunicorn（gthread）
- 前端：Vue 3、Vite、Vue Router、Pinia、Axios
- Python 依赖管理：uv（`pyproject.toml` + `uv.lock`）
- 测试：pytest

```txt
backend/
  app/                 Flask API 应用（应用工厂），不托管前端
    api/               HTTP 蓝图：鉴权、参数读取与响应
    services/          业务逻辑；practice/、competition/、bank/、bank_import/ 为职责子包
    infra/             Redis 共享基础设施：限流、分布式锁、WebSocket 广播、比赛调度
    models/            SQLAlchemy 模型
    errors.py          统一 JSON 错误、ApiError 与 500 处理
    security.py        Origin/CORS 校验、响应安全头
    extensions.py      Flask 扩展单例
    config.py          环境变量部署配置校验
    limits.py          业务策略常量（限额、窗口、调度间隔等）
  migrations/          Alembic 迁移（0001_initial 为 PostgreSQL 唯一起点基线，由当前模型生成）
  tests/               精简的后端测试
  wsgi.py              应用入口（加载 backend/.env）
  pyproject.toml       Python 项目配置（运行时依赖 + dev 依赖）
  uv.lock              锁定全部 Python 依赖（uv 管理）
  .env.example         环境变量示例
frontend/
  src/api/             Axios 实例与 API/WebSocket 地址解析
  src/stores/          auth / practice 状态
  src/views/           登录、注册、题库、练习、历史、比赛、管理员页面
  src/router/          路由与守卫
scripts/
  build.sh             构建独立前端到 frontend/dist
  dev.sh               开发模式：Flask(:5000) + Vite(:5173，代理 /api 与 WebSocket)
  start.sh             后端生产模式：迁移 + Gunicorn(:8000，默认仅本机 127.0.0.1)
compose.yml            Docker Compose 一键部署（PostgreSQL + Redis + 后端 + 前端，前端默认 http://localhost:8080）
.env.example           Compose 配置示例（复制为根目录 .env 使用）
backend/Dockerfile     后端镜像：迁移、初始化管理员、Gunicorn
frontend/Dockerfile    前端多阶段构建 + Nginx 同源代理
docs/                  api.md / decisions.md
```

## 快速开始

环境要求：使用 Docker Compose 部署只需 Docker Engine 与 Compose v2；本地开发需要 Python ≥ 3.11、Node.js ≥ 20、PostgreSQL、Redis 与 [uv](https://docs.astral.sh/uv/getting-started/installation/)。

### 1. Docker Compose 一键部署（推荐）

```bash
cp .env.example .env
# 必填：生成随机密钥并写入 .env 的 SECRET_KEY
python3 -c 'import secrets; print(secrets.token_hex(32))'
# 编辑 .env：填写 SECRET_KEY，按需修改端口或预先设置管理员初始密码
docker compose up -d --build
# 打开 http://localhost:8080
```

- 默认前端端口为 **8080**（只将前端端口映射到宿主机），不占用 80；修改根目录 `.env` 的 `FRONTEND_PORT` 即可换端口。默认监听 `0.0.0.0`，只允许本机访问可设 `FRONTEND_BIND=127.0.0.1`。后端 8000 只在 Compose 内部网络暴露。
- Compose 会同时启动 PostgreSQL 17 服务（数据卷 `entry-arena-postgres-data`）与 Redis 7 服务（数据卷 `entry-arena-redis-data`，用于限流、分布式锁、WebSocket 广播与比赛调度）；`SECRET_KEY` 必须通过根目录 `.env` 提供，首次启动会自动执行数据库迁移。若数据库中没有管理员，会按 `ADMIN_USERNAME`（默认 `admin`）创建管理员：在首次启动前于根目录 `.env` 设置 `ADMIN_PASSWORD` 即可使用指定初始密码；未设置时会随机生成并打印到后端容器日志：

  ```bash
  docker compose logs backend | grep "Generated administrator initial password"
  ```

  管理员创建后，再修改 `ADMIN_PASSWORD` 不会重置已有账号密码；请登录后在「个人中心」的「修改密码」中修改初始密码。
- 需要内置示例题库时，在首次启动前设置 `SEED_DEMO=true`（默认关闭）。
- 全部业务数据保存在 PostgreSQL 数据卷 `entry-arena-postgres-data`，Redis 运行状态保存在 `entry-arena-redis-data`（开启 AOF 且 `maxmemory-policy noeviction`，避免限流计数、连接租约或锁被淘汰）。`docker compose down` 不会删除数据；`docker compose down -v` 会清空业务数据库与 Redis。`SECRET_KEY` 只由根目录 `.env` 管理，不存放在任何数据卷中；请将 `.env` 与数据卷一起备份并妥善保管，修改 `SECRET_KEY` 会使现有登录会话全部失效。PostgreSQL 默认只映射到宿主机 `127.0.0.1:${POSTGRES_PORT:-5432}`，Redis 默认只映射到宿主机 `127.0.0.1:${REDIS_PORT:-6379}`（均仅用于本机排障，生产请保持仅内网可达并配置认证/防火墙）；默认密码仅用于内网，生产环境务必在首次启动前修改根目录 `.env` 中 `DATABASE_URL` 的密码（Compose 的 postgres 容器会从 URL 解析并初始化库名、用户、密码；密码请只使用字母、数字、短横线等 URL 安全字符，避免 `@ : / # % ? & $` 和空格）。
- 前端 Nginx 提供 SPA 静态文件与 history 路由回退，并将 `/api/`（含 WebSocket `Upgrade`）同源代理到后端的 `backend:8000`，因此浏览器无需配置跨域来源。Compose 已设置 `TRUSTED_PROXY_HOPS=1`。
- 更新代码：`docker compose up -d --build`；查看状态/日志：`docker compose ps`、`docker compose logs -f backend`。
- Compose 自身提供 HTTP。对公网部署时建议在外层再放 HTTPS 反向代理，并设置 `SESSION_COOKIE_SECURE=true`、`FRONTEND_ORIGINS=https://你的域名`。

### 2. 后端准备

需要可用的 PostgreSQL（14+）数据库与 Redis；`DATABASE_URL` 必填（格式为 `postgresql+psycopg://...`），`REDIS_URL` 必填（格式为 `redis://...`，本地示例 `redis://127.0.0.1:6379/0`）。

```bash
cd backend
uv sync --locked
cp .env.example .env          # 修改其中的 DATABASE_URL（或直接 export）
python3 -c 'import secrets; print(secrets.token_hex(32))'   # 将输出写入 .env 的 SECRET_KEY
FLASK_APP=wsgi uv run flask db upgrade
FLASK_APP=wsgi uv run flask create-admin --username admin --password '<强密码>'
# 可选：三列示例题库（自动标记为比赛套题）
FLASK_APP=wsgi uv run flask seed-demo --admin-password '<强密码>'
# 可选：随机密码的演示普通用户
FLASK_APP=wsgi uv run flask seed-demo-user
```

uv 会根据 `pyproject.toml` 创建/复用 `backend/.venv`，并按 `uv.lock` 安装依赖；`uv run` 会自动确保环境与锁文件一致。升级依赖时使用 `uv lock --upgrade`，提交更新后的 `uv.lock`。

项目通过 `backend/uv.toml` 将默认索引固定为清华大学 TUNA 镜像（`https://pypi.tuna.tsinghua.edu.cn/simple`），本地和 Docker 构建均使用该源；`uv.lock` 中记录的下载地址也已同步指向该镜像。

### 3. 开发模式

```bash
./scripts/dev.sh        # 自动安装依赖并迁移数据库
# 打开 http://127.0.0.1:5173
```

### 4. 生产模式（手动前后端独立部署）

```bash
# 后端：只提供 /api 与比赛 WebSocket
FRONTEND_ORIGINS=https://trainer.example.com ./scripts/start.sh
# 默认 127.0.0.1:8000；如需让局域网访问，显式设置 HOST=0.0.0.0

# 前端：构建时将 API 地址写入产物，然后独立部署 frontend/dist
cd frontend
VITE_API_BASE_URL=https://api.example.com/api npm run build
# 把 dist/ 交给 Nginx、对象存储/CDN 等静态站点托管；history 路由回退到 index.html
```

- 前端与后端不同源时，后端用 `FRONTEND_ORIGINS` 列出前端完整来源（逗号分隔）；该配置同时控制 CORS（含凭证）、修改类请求 Origin 校验和 WebSocket 握手校验。
- 跨站部署（例如 `app.example.com` → `api.example.com` 且属于不同站点）需要 HTTPS，并设置 `SESSION_COOKIE_SAMESITE=None`、`SESSION_COOKIE_SECURE=true`，否则浏览器不会携带 Session Cookie；同站不同端口/子域可保持默认 `Lax`。「记住我」Cookie 自动跟随这两项。
- 若通过 Nginx 把前端的 `/api` 反向代理到后端（同源部署），构建时保持 `VITE_API_BASE_URL=/api`，并确保代理配置了 WebSocket `Upgrade`/`Connection` 头。Nginx 与前端托管需自行配置 CSP，至少允许连接 API 的 HTTPS/WSS 来源（例如 `connect-src 'self' https://api.example.com wss://api.example.com`）；Flask 响应上的 CSP 只作用于 API 响应，不会保护独立部署的前端页面。
- 后端限流、分布式锁、WebSocket 广播与跨 worker 连接计数全部由 Redis 承载；`scripts/start.sh` 默认 **`WORKERS=2` + `THREADS=64`**，可水平扩展多个 worker/实例（连接同一 Redis 时使用相同 `REDIS_KEY_PREFIX` 即可共享全部状态；不同环境请使用不同前缀）。每个打开的 WebSocket 占用一个线程。默认每个用户最多 4 个、全局最多 32 个 WebSocket（全局上限跨所有 worker 生效）；调度器每个周期用短租约 Redis 锁选出一个 worker 执行到点检查。
- 放在 Nginx 等反向代理后面时，将 `TRUSTED_PROXY_HOPS` 设为代理层数（例如 1）以使用 `X-Forwarded-For/Proto/Host`；直连部署保持默认 `0`，不要信任客户端伪造的转发头。

手动运行时的可用环境变量：`HOST`、`PORT`、`WORKERS`、`THREADS`（start.sh）、`BACKEND_PORT`、`FRONTEND_PORT`（dev.sh）、`VITE_API_BASE_URL`（前端构建）。

## 环境变量（`backend/.env` 或 Shell）

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `SECRET_KEY` | 无默认值（启动校验） | 必须配置至少 32 位高随机性字符串；缺失或占位值启动即失败，轮换后旧会话全部失效 |
| `DATABASE_URL` | 手动部署必填；Compose 默认 `postgresql+psycopg://entry_arena:entry-arena-change-me@postgres:5432/entry_arena` | PostgreSQL 连接串，必须以 `postgresql+psycopg://` 开头，如 `postgresql+psycopg://entry_arena:密码@127.0.0.1:5432/entry_arena`。Compose 与手动部署统一使用该变量（Compose 中主机名为 `postgres`） |
| `REDIS_URL` | 手动部署必填；Compose 默认 `redis://redis:6379/0` | Redis 连接串，支持 `redis://`、`rediss://` 或 `unix://`；限流、分布式锁、WebSocket 广播/连接计数与调度器共用此 Redis |
| `REDIS_KEY_PREFIX` | `entry-arena` | 所有 Redis key 的命名空间；共享同一 Redis 的多套环境必须设为不同前缀 |
| `REDIS_MAX_CONNECTIONS` | `128` | 每个进程的 Redis 连接池上限（含限流、锁、pub/sub 与调度器） |
| `REDIS_LOCK_TTL_SECONDS` / `REDIS_LOCK_WAIT_SECONDS` | `120` / `30` | 分布式锁租约时长（worker 崩溃后由 TTL 自动释放） / 业务请求等待锁的最长时间（秒）；等待超时返回 503 |
| `FLASK_DEBUG` | `0` | 开发调试开关，生产保持 `0` |
| `SESSION_COOKIE_SECURE` | `false` | HTTPS 下设为 `true`；「记住我」Cookie 自动跟随 |
| `SESSION_COOKIE_SAMESITE` | `Lax` | 跨站独立前端部署设为 `None`（需 HTTPS 与 Secure）；「记住我」Cookie 自动跟随 |
| `FRONTEND_ORIGINS` | 空 | 独立前端完整来源，逗号分隔；用于 CORS、请求/WS Origin 校验 |
| `TRUSTED_PROXY_HOPS` | `0` | 可信反向代理层数；>0 时启用 Werkzeug `ProxyFix` 解析转发头 |
| `WS_MAX_CONNECTIONS_PER_USER` | `4` | 每个用户最多同时保持的比赛 WebSocket 数量 |
| `WS_MAX_CONNECTIONS_TOTAL` | `32` | 全部 worker 共享的全局最多同时保持的比赛 WebSocket 总数（由 Redis 计数） |
| `WS_CONNECTION_LEASE_SECONDS` | `30` | WebSocket 连接计数租约；存活连接自动续租，worker 崩溃后自动过期释放 |
| `BANK_IMPORT_MAX_BYTES` | `10485760`（10MB） | 题库导入单文件最大字节数（仅上传解析接口生效，其它接口仍保持 2MB JSON 限制） |
| `BANK_IMPORT_TEMP_DIR` | 系统临时目录 | 可选：上传临时文件所在目录；请求结束前一定删除 |

口令长度、登录/注册/邀请码限流、每用户题库/比赛/练习配额、题库导入限流与解析超时、比赛调度间隔与提交宽限期、连接池大小等都**不是环境变量**：它们是固定策略，集中定义在 `backend/app/limits.py`（连接池等基础设施常驻值在 `backend/app/config.py`）。

## Docker Compose 配置（项目根目录 `.env`，示例见 [.env.example](./.env.example)）

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `DATABASE_URL` | `postgresql+psycopg://entry_arena:entry-arena-change-me@postgres:5432/entry_arena` | 数据库连接串，同时也是 postgres 容器首次初始化的来源（自动解析出库名、用户、密码）；主机名保持 `postgres`，密码只使用字母、数字、短横线等 URL 安全字符（避免 `@ : / # % ? &` 和空格） |
| `POSTGRES_PORT` | `5432` | PostgreSQL 映射到宿主机 `127.0.0.1` 的端口（仅本地排障，可选） |
| `REDIS_URL` | `redis://redis:6379/0` | Redis 连接串（Compose 服务名 `redis`）；手动部署改为 `redis://127.0.0.1:6379/0` 等 |
| `REDIS_PORT` | `6379` | Redis 映射到宿主机 `127.0.0.1` 的端口（仅本地排障，可选） |
| `REDIS_KEY_PREFIX` | `entry-arena` | Redis key 命名空间（限流、锁、WebSocket 计数与 pub/sub 频道） |
| `REDIS_MAX_CONNECTIONS` | `128` | 每个后端进程的 Redis 连接池上限 |
| `FRONTEND_PORT` | `8080` | 浏览器访问端口，映射到前端容器 Nginx 的 80 |
| `FRONTEND_BIND` | `0.0.0.0` | 宿主机监听地址；仅本机可设为 `127.0.0.1` |
| `ADMIN_USERNAME` | `admin` | 首次创建管理员时使用的用户名 |
| `ADMIN_PASSWORD` | 空 | 首次创建管理员时的密码；留空则随机生成并打印到日志（不会覆盖已有管理员） |
| `SEED_DEMO` | `false` | 首次启动后是否创建内置示例题库 |
| `SECRET_KEY` | 无默认值（必填） | 必须在根目录 `.env` 提供至少 32 位高随机性字符串；缺失、占位或低强度时后端拒绝启动，修改后现有登录会话全部失效 |
| `WORKERS` | `2` | Gunicorn worker 数；多 worker 通过 Redis 共享限流、锁、广播与调度状态 |
| `THREADS` | `64` | 每个 Gunicorn worker 的 gthread 线程数（每个打开的 WebSocket 占用一个线程） |
| `WS_MAX_CONNECTIONS_PER_USER` / `WS_MAX_CONNECTIONS_TOTAL` | `4` / `32` | 每个用户 / 全局（跨 worker，Redis 计数）WebSocket 连接上限 |
| `WS_CONNECTION_LEASE_SECONDS` | `30` | WebSocket 连接租约秒数；worker 崩溃后连接计数自动释放 |
| `SESSION_COOKIE_SECURE` | `false` | 外层使用 HTTPS 时设为 `true` |
| `FRONTEND_ORIGINS` | 空 | 默认同源无需设置；外层终止 HTTPS 时设为 `https://你的域名` |

Compose 与手动部署使用同一种 `DATABASE_URL` 格式：Compose 在项目根目录 `.env` 配置（主机名 `postgres`），手动部署在 `backend/.env` 或 Shell 配置（主机名 `127.0.0.1` 或实际数据库地址）；只需维护 `DATABASE_URL`，无需单独设置 `POSTGRES_USER` / `POSTGRES_PASSWORD` / `POSTGRES_DB`。Compose 的 postgres 容器启动时会从 `DATABASE_URL` 解析出这些信息用于首次初始化。

## CLI 命令（在 `backend/` 下，通过 uv 运行）

| 命令 | 说明 |
| --- | --- |
| `FLASK_APP=wsgi uv run flask db upgrade` | 应用数据库迁移（PostgreSQL，基线 `0001_initial`） |
| `FLASK_APP=wsgi uv run flask create-admin --username admin --password '...' [--nickname ...] [--branch ...]` | 创建管理员（密码缺省时交互输入） |
| `FLASK_APP=wsgi uv run flask seed-demo --admin-password '...' [--admin-username admin] [--questions 10]` | 创建/补全三列示例题库与管理员（幂等） |
| `FLASK_APP=wsgi uv run flask seed-demo-user` | 创建随机密码的演示普通用户并打印凭据 |

## 测试

后端测试使用 PostgreSQL 与 Redis，需指向专用测试库（每个用例会 drop/create 全部表）和专用 Redis 数据库（默认 `redis://127.0.0.1:6379/15`；每个测试应用还会自动加随机 key 前缀隔离）。例如：

```bash
cd backend
TEST_DATABASE_URL=postgresql+psycopg://entry_arena:密码@127.0.0.1:5432/entry_arena_test \
TEST_REDIS_URL=redis://127.0.0.1:6379/15 \
uv run pytest -q

cd ../frontend
npm run lint          # ESLint 9 + eslint-plugin-vue：模板未定义绑定等检查
npm run build
```

Compose 中的 PostgreSQL 默认只创建 `DATABASE_URL` 路径指定的库（默认 `entry_arena`）；跑测试前需先创建 `entry_arena_test`（如 `docker compose exec postgres createdb -U entry_arena entry_arena_test`，用户名按 `DATABASE_URL` 中的用户名调整）。Compose 的 Redis 默认无认证且只评估宿主机回环；测试与生产不要共用同一个 Redis 数据库。

测试覆盖认证与限流、密码修改/重置及会话版本吊销、用户名大小写规范化、管理员审计日志与搜索、题库审核与按列练习、题库 PDF/Excel 导入（格式/大小/行列限制、临时文件清理、不落库、含 JS 的 PDF 不被执行、ZIP 炸弹与超时拒绝）、历史快照、退出后继续/练习取消/最近记录、任意与超长输入的安全判定、错误提示偏好与比赛覆盖、比赛邀请码/阈值/排行榜、服务端计时、限时比赛倒计时/宽限提交/到点强制提交、配额与竞态回归、计分纯函数及 CLI 初始化；另覆盖蓝图前缀、无 SPA 托管、CORS 凭证预检、Origin 方案校验、可信代理转发头、WebSocket 连接上限/吊销与真实 WebSocket 推送/鉴权。

## 业务规则摘要

- 题库状态（显示名：`ready` 已就绪，`pending` 审核中，`approved` 已通过，`rejected` 已驳回）：`ready → pending → approved`；`pending → rejected → pending`；`pending/approved → ready`；仅 `ready`/`rejected` 可编辑。
- 题目：`columns` 是有序的 `[{key, header}]`，每道题的 `values` 与列位置对齐；字符串严格相等，保留前导零、空格、大小写。
- 计时：会话创建本身不计时；首次 `shown` 回执记录服务端收包时间 `timing_started_at`。正式 `duration_ms` 为该起点到终点之差：若 `finish` 之前最近一次服务端确认的已完成分段（`draft=null`）的 `seq`/`inputs` 与最终答案完全一致，终点取该分段服务端收包时间；否则取首次被接受的 `finish` 服务端收包时间。提交请求自身的卡住或重试因此不会继续增加用时；若最后一格时已断网导致完成分段也未能到达服务器，则只能从恢复后端点收包时计（不使用不可信的客户端时钟）。限时比赛仍封顶到截止时间。分段确认与终结确认按 `seq`/`prev_hash`/内容摘要串联，服务端保存收包时间线、哈希、字符数与行数；分段账本本身不保存明文，但 session 会保留最新一份规范化进度快照（含当前草稿）用于倒计时强制提交；客户端上报的用时字段不参与计时。被接受的 `finish` 可幂等重试，不重新计分，也不追加重叠分段。
- 计分：按单元格独立判定对错（严格相等），整次作答计算一个 0–100 的「净正确工作量」分：练习与比赛的 `score = raw_score = round(100 × (1 − e^(−weighted_speed_cpm/800)), 1)`（见 `backend/app/services/scoring.py`），比赛随后经阈值门控。只有完全正确的格计入工作量：`total_chars` 是正确格目标内容的非空白 Unicode 字符数，`weighted_units` 是正确格按字符难度加权的单位之和（数字与常见标点为 6、小写字母 7、大写字母与符号 9、汉字及其他文字 14、其余字符 7，空白 0）；错误、空白和未完成格均为 0。`weighted_speed_cpm = round(weighted_units × 60000 / duration_ms, 1)`；`speed_cpm = round(total_chars × 60000 / duration_ms)`；`speed_factor = round(1 − e^(−weighted_speed_cpm/800), 4)`；`duration_ms<=0` 或 `weighted_speed_cpm > 6000` 时 `speed_factor=0`（后者 `speed_plausible=false`）。`accuracy = correct_cells / counted_cells`：`counted_cells` 为从开头到最后一个非空输入所在格（含）的计分项，之后未完成格 `fields_in_scope=false` 且不计入分母；若该最后一格只是目标的正确开头且未输完，则同样视为未完成、`fields_in_scope=false`，不计分也不计入完成度；未输完但已含错误的格则照常计入并判错；`wrong_cells = counted_cells - correct_cells`；`total_cells` 为全部格数，没有计分项时正确率 0、得分 0。`overall_accuracy = correct_cells / total_cells`，`completion_rate = completed_cells / total_cells`（已填写非空白内容的计分格占比，不含被忽略的末尾未输完正确前缀）；完成度另作比赛阈值。`duration_ms` 为服务端收包计时（`shown` 至 `finish`）。提交内容不限制长度、不做字符过滤；超长或任意错误输入都可提交，但该格严格比较不相等即判错。结束提交要求带与 `answers` 一致的终结分段，全部校验通过后答案和分段才一起入库。
- 错误提示偏好：每个用户有 `show_error_hints`（默认开启），控制答题过程中是否即时标红错误单元格；比赛另有 `show_error_hints`（`null` 跟随个人、`true`/`false` 强制覆盖个人设置），创建者可在草稿/报名阶段修改，开始后锁定。
- 退回修改偏好：每个用户有 `allow_answer_revision`（默认开启），控制普通练习中是否可点击已完成题目的任一输入项退回编辑该行，保存后按新输入重新计分；编辑或取消期间，下一行尚未提交的输入草稿会保留并恢复。比赛另有 `allow_answer_revision`（`null` 跟随个人、`true`/`false` 强制覆盖个人设置），创建者可在草稿/报名阶段修改，开始后锁定。关闭时每行提交后不能再修改；服务端仍在结束时接收最终答案列表，限制由前端执行。
- 比赛：状态 `draft → open → running → finished`；`visibility` 为 `public`（默认）或 `private`。`countdown_seconds` 为 0（默认，不限时）或 1–86400 的整数秒，仅 `draft`/`open` 可改；它是**每位参赛者的限时**，从该参赛者的首次 `shown` 服务端确认时起算，其个人截止时间 `deadline_at = timing_started_at + countdown_seconds` 仅存在于 session 的嵌套比赛快照中，开始比赛不会开始任何人的答题计时。后台调度器默认每秒检查一次：对每个已开始答题且超过个人 `deadline_at + 2 秒宽限期` 的 `in_progress` 参赛者，由其 session 的 `latest_snapshot` 强制提交并计分（终结分段推进哈希链，`auto_submitted=true`，用时封顶为该人的 `countdown_seconds`），其他参赛者不受影响；有变更时推送 WebSocket 快照。宽限期内到达的正常 `finish` 仍按最终答案计分但用时封顶；宽限期外不能再确认或提交进度。某人的限时只约束本人，晚到尚未开始的人仍可开始并取得完整时长；无论是否限时，当所有已加入参赛者都已完赛或放弃时房间自动结束（不限时比赛在最后一名参赛者提交时立即检查并结束）；已加入但从未开始的人会保持房间开放，创建者可随时手动结束并将未完成者置为 abandoned。公开比赛显示在列表且可通过 `POST /api/competitions/{uuid}/join` 直接加入；私有比赛不显示在未参加者的列表中（创建者、管理员和已加入者仍可见），须通过 `POST /api/competitions/join` 提交邀请码加入。只有创建者能修改设置、发布、开始、结束；创建者默认只主持、不自动参赛，如需参赛须主动加入；每位参赛者仅一次答题机会。比赛阈值仍作为硬门：`speed_cpm`（未加权字符/分钟）、`accuracy` 或 `completion_rate` 低于阈值时 `thresholds_met=false`、`score=0`，`raw_score` 保留净正确工作量公式算出的 0–100 原始分；达到阈值时 `score=raw_score`。详情页通过 `/api/competitions/{uuid}/ws` 接收按当前用户生成的实时快照，不轮询。
- 选列：普通练习由练习者开始前选择；比赛由创建者在创建/编辑时统一选择并对全体参赛者生效，开始答题时按所选列生成快照。
- 安全基线：所有 API 响应附加 CSP / X-Frame-Options / nosniff 等安全头；修改类 `/api` 请求和 WebSocket 握手校验完整 `Origin`（协议+主机+端口，同源或 `FRONTEND_ORIGINS`）；跨源 API 仅对受信前端返回精确的 CORS 来源与 `Access-Control-Allow-Credentials`；Flask 不提供任何 SPA/静态资源路由；邀请码仅创建者/管理员能看到；私有比赛列表隐藏且必须提交邀请码，公开比赛可直接加入；管理员对用户/题库/套题的关键操作写入 `audit_logs`；会话带 `session_version`，改密、重置密码和禁用账号会立即失效旧会话与记住 Cookie，并关闭该用户的比赛 WebSocket；竞赛/题库/练习/管理员等关键写操作通过 Redis 分布式可重入锁跨 worker/实例防竞态。
- 删除题库后历史记录仍保留；删除已结束比赛后练习历史仍保留。
