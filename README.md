# 投放通 · 回收点在线搜索与样本回流

纱河片区再生网络的 7 人调度组维护回收点接收清单。过去每次开放时间和接收物变化都要重发一份表，查询服务降级时仍可能把居民引到停收点。复盘查找失败反馈时，运营从最新表调出的条件也会覆盖搜索当时使用的条件。

投放通用有效版本和现场开放窗口提供在线检索，在 Redis 故障或运营手动切换时使用复核清单。服务保存实际展示过的站点版本。运营对这份曝光登记反馈并可追记更正；异步样本任务使用曝光时的原始特征和指定截点的反馈。站点、调度名单和事件均为合成数据。

## 启动与权限

```sh
cp .env.example .env
docker compose up -d --build --wait
docker compose exec -T backend python -m scripts.seed_demo
curl http://localhost:18397/health
```

网关为 `http://localhost:18397`，后端直连为 `http://localhost:19397`，数据库端口为 `17897`。接口描述位于 `/openapi.json`。用 `POST /auth/login` 提交用户名、口令获取 JWT，业务请求带 `Authorization: Bearer <token>`。

| 账号 | 演示口令 | 操作 |
| --- | --- | --- |
| viewer | viewer-wangxu-demo | 查看有效版本、流量策略、曝光、反馈与离线样本 |
| operator | operator-wangxu-demo | 发起在线检索、记录及更正反馈、提交样本任务 |
| admin | admin-wangxu-demo | 运营权限、发布接收规则版本、切换检索策略、查看审计 |

## 调度剧本

1. 2026-12-06 10:00，运营从网格 (10,10) 咨询玻璃投放，发送 `POST /searches` 和 `{"event_at":"2026-12-06T10:00:00+08:00","material":"glass","grid_x":10,"grid_y":10,"max_results":2}`。
2. 主链路返回河埠分类角和运河再生亭，首次为 `cache_miss`。相同查询在 45 秒内可复用 Redis 缓存。使用 `GET /searches/{id}` 读取该次实际曝光及其版本。
3. 10:05 回访先记为未接收，经 `POST /searches/{id}/feedback` 提交 `point_code`、曝光中的 `revision_id`、`observed_at`、`outcome=declined` 和反馈说明。
4. 调度通知更换接收窗口，管理员在 `POST /points/RIVER/revisions` 发布 09:30 生效的补记。新查询可读到该版本，原曝光保留旧版。
5. 10:12 管理员在 `POST /serving-policy` 填写 `{"mode":"fallback","rationale":"切换预审玻璃回收站清单"}`。再次检索使用运河再生亭和环桥代收站，仍审查开放时间与接收条件。
6. 10:20 运营核对回访后把结果更正为 `accepted`。向同一反馈入口提交原曝光版本和原反馈 ID `supersedes`。反馈历史会留下两条记录。
7. 调度分别生成标签截点为 10:10 和 10:30 的样本。提交 `POST /sample-runs`，带 `starts_at`、`ends_at`、`label_cutoff`，由 `/jobs/{id}` 返回样本任务结果，之后读 `/sample-runs/{run_id}`。
8. 对照两批样本均使用曝光时 81 分的接收状态。只有晚一批采用更正后的反馈。

## 规则口径

- 查询按网格曼哈顿距离排序，距离相同按接收评分降序及编号升序。时段在 UTC+8 下按“含开启、不含关闭”判定。规则版本按查询事件时间筛选，距离超限、凭证关闭、物料不接收的点均不输出。
- 主链路缓存 45 秒。缓存键含精确事件时刻、查询参数和版本表世代计数。查询事务以一致快照选择版本。Redis 连接、读取或写入失败时进入同一复核清单，日志区分 `cache_failure` 和人工 `policy_override`。
- 允许在同一投放点追加生效时间不同的修订。已经记录的曝光与原版主键绑定。标签必须匹配实际呈现点、原版和反馈发生时间；更正须引用最新反馈。
- 训练窗口按搜索事件时间取左闭右开区间。标签事件不晚于截值，同一曝光选截值前最新一条。样本关联曝光版的物料、时刻和接待分，避免用后来补录的版本覆盖特征。窗口最大 31 天，标签基于 worker 计算时已录入的记录。
- 样本 JSON 支持 `limit` 与 `offset` 分页。演示没有训练模型和个人身份数据。

## 回流总账

总账从既有样本窗口入口生长：`POST /sample-runs` 物化的 `drop_samples` 是唯一数据源，不另起查询口径，避免同一批曝光在每晚并入时被重复计算。每个就绪样本窗口在总账中恰好占一个格位（`ledger_cells.run_id` 唯一），格内按物料留存逐格明细 `ledger_cell_materials`；`GET /ledger` 的各物料接收率由逐格明细求和得到，与 `GET /ledger/cells/{id}` 的格内明细完全一致。

| 接口 | 权限 | 说明 |
| --- | --- | --- |
| `GET /ledger` | 登录 | 总账账面：格位状态计数、合计与各物料接收率 |
| `GET /ledger/cells` | 登录 | 格位列表，支持 `period`、`status`、`limit/offset` |
| `GET /ledger/cells/{id}` | 登录 | 单格头与逐格物料明细；无反馈窗口为 `status:"no_judgeable"` 且带 `message:"暂无可判样本"` |
| `GET /ledger/cells/{id}/materials` | 登录 | 仅返回该格的逐格物料明细 |
| `POST /ledger/cells` | operator/admin | 凭 `{"run_id":...}` 把样本窗口并入总账；幂等，新建返回 201，重跑返回同一格 200 且 `created:false` |
| `POST /ledger`、`POST /ledger/merge` | operator/admin | 直接提交窗口三元组（同 `SampleWindow`，可选 `idempotency_key`），复用样本物化后落格；相同窗口或相同键的并发提交只落一份 |
| `POST /ledger/cells/{id}/rebuild` | operator/admin | 原地重算同一格，不新增格位 |
| `POST /ledger/ingest` | operator/admin | 每晚并入：把尚无格位的就绪窗口批量入帐；`run_ids` 可重算指定窗口；重复执行不新增格位 |
| `GET /ledger/policy` | 登录 | 读取馆里规定的更正归属口径 |
| `PUT /ledger/policy`（`POST /ledger/policy` 同效） | admin | `exposure_month`（更正随曝光月，算本月，默认）或 `correction_month`（按更正反馈发生月，跨月算下月）；接受 `本月`、`下月`、`current_month`、`next_month` 等别名 |
| `POST /ledger/monthly-reports` | operator/admin | 按当前口径发布 `YYYY-MM` 月报并写入不可变快照；重复发布返回原报（200，`reused:true`） |
| `GET /ledger/monthly-reports`、`GET /ledger/monthly-reports/{period}` | 登录 | 列表与原样读取已发布月报；改口径、重算格位都不影响已发快照。根别名 `/monthly-reports` 与 `/ledger/reports` 同效 |

每晚并入也可在后端容器执行 `python -m scripts.build_ledger [--limit 500] [--run-ids 1,2]`，与 `POST /ledger/ingest` 共用同一幂等实现；worker 注册了 `build_ledger_cell` 与 `ledger_nightly_merge` 任务。

重跑、断点续跑与并发的落位保证：格位对 `run_id` 有唯一约束；构建在单事务内对样本运行行 `FOR UPDATE` 并取按 run 的咨询锁，物料明细以 `ON CONFLICT DO UPDATE` 全量重写；窗口直提使用确定性 `batch_key`（窗口三元组的 UTC 哈希或客户端幂等键）+ 部分唯一索引 + 批次咨询锁串行化。任何中断都随事务原子回滚，重试仍只落一格；两班同时提交同一窗口也只有一份。

月底补录更正算本月还是下月由馆里通过 `/ledger/policy` 决定；发布月报时把当时口径与各物料数字一起冻结进 `snapshot`，已发布月报此后原样可查。无反馈的窗口（有曝光但截点前没有任何判样反馈，或窗口内无样本）不会被当成零接收，而是明确报 `暂无可判样本`。

性能口径：迁移 `013_reflow_ledger.sql` 把 `drop_samples.material` 固化为存储生成列并建 `(run_id, material)` 索引，同时补反馈窗口排序索引；总账为单条集合化 `GROUP BY`，无逐行循环。31 天、20 万条曝光的窗口下，总账构建本地实测约 0.6 秒（重算约 0.2 秒），经 HTTP 的整批并入接口约 1–3 秒，查询类接口均在 0.1 秒内，满足 10 秒内完成。

## 技术与运维

| 模块 | 实现 |
| --- | --- |
| Web、JWT 和错误处理 | Python 3.11.2、FastAPI，`backend/main.py` 与 `backend/core/` |
| 策略、开放窗口和曝光 | `backend/domain/serving.py`、`route_cache.py`、`policies.py`，PostgreSQL 快照及 Redis |
| 反馈和特征 | `backend/domain/feedback.py`、`samples.py`，业务 SQL 位于 `backend/migrations/` |
| 回流总账与月报 | `backend/domain/ledger.py`、`ledger_routes.py`、`scripts/build_ledger.py`，迁移 `013_reflow_ledger.sql` |
| 网关 | Nginx 转发 API |

枚举 `Material`、`Route`、`Outcome` 在 `backend/domain/contracts.py` 维护，迁移 `010_collection_network.sql`、`011_exposure_history.sql`、`012_learning_samples.sql`、`013_reflow_ledger.sql` 提供持久化限制。五个容器均可用 `docker compose ps` 查看，排查时用 `docker compose logs backend worker`。本地开发从 `backend/` 装载 `requirements.txt` 后用 `uvicorn main:app --reload`，提供 `DATABASE_URL`、`REDIS_URL`、`JWT_SECRET`。Compose 端口通过 `GATEWAY_PORT`、`BACKEND_PORT`、`DB_PORT` 配置，`SEED_DEMO` 控制自动导入。共享环境应更换演示口令和密钥。用 `docker compose down -v` 清理本地演示。

MIT 许可。详见 [LICENSE](LICENSE)。

## 目录结构

```text
├── backend/                 FastAPI 应用、业务处理和后台任务
│   ├── main.py              应用入口，注册 API 路由并在启动时执行数据库迁移
│   ├── Dockerfile           构建 API 和 worker 共用的 Python 镜像
│   ├── requirements.txt     Python 依赖清单
│   ├── core/                运行配置、权限、数据库、审计与任务队列
│   │   ├── config.py        读取数据库、Redis 和应用运行配置
│   │   ├── auth_routes.py   登录和身份查询接口
│   │   ├── jobs.py          后台任务入队与状态查询
│   │   └── queue_worker.py  从 PostgreSQL 取任务，执行后记录结果并更新 Redis 心跳
│   ├── domain/              回收站点版本、在线查询与降级、曝光反馈和训练样本
│   │   ├── routes.py        业务 API 的路由入口
│   │   ├── route_cache.py   管理 Redis 的站点查询缓存
│   │   ├── serving.py       按版本与开放时段提供查询、降级和曝光记录
│   │   ├── feedback.py      保存与曝光关联的反馈和更正
│   │   ├── samples.py       根据曝光原特征与反馈截点生成训练样本
│   │   ├── ledger.py        回流总账：格位、逐格物料明细、更正归属口径与月报快照
│   │   ├── ledger_routes.py 总账、口径策略与月报 API（含根路径别名）
│   │   ├── tasks.py         为 worker 注册本项目的异步任务
│   │   └── seed.py          准备业务演示数据
│   ├── migrations/          按编号执行的 PostgreSQL 迁移，覆盖回收网络、曝光历史、学习样本与回流总账
│   │   ├── 001_core.sql     创建账号、审计事件和任务队列表
│   │   └── 013_reflow_ledger.sql 总账格位、逐格明细、口径设置与不可变月报
│   └── scripts/             演示环境初始化与每晚总账并入命令
│       ├── seed_demo.py     初始化演示账号并导入业务样例
│       └── build_ledger.py  幂等执行每晚回流总账并入
├── gateway/                 Nginx 网关配置
│   └── default.conf         转发 HTTP 请求到 API，并限制登录频率
├── .env.example             本地启动所需的环境变量示例
└── docker-compose.yml       编排网关、API、worker、PostgreSQL 与 Redis
```
