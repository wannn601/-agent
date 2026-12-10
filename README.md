# 数据分析 Agent

上传 CSV / Excel，用自然语言提出分析需求，Agent 自主规划、查询数据、执行 Python、生成 ECharts 图表，并给出带数值的分析结论。全过程通过 SSE 实时推送、落库、可回放，支持人工确认与取消。

技术栈：Python 3.11 + FastAPI + SQLAlchemy + SQLite + pandas / Docker 沙箱 + React 18 + Vite 5 + TypeScript + TailwindCSS + ECharts。ReAct 内核为手写实现，未使用任何 Agent 框架。

## 一、架构

```
浏览器 (React)
   │  REST + SSE
   ▼
FastAPI (/api/v1)
   ├─ auth / datasets / analysis / sessions / eval
   ├─ agent/runner  ── 后台线程：规划器 + 手写 ReAct 循环
   │     ├─ services/llm         OpenAI 兼容接口（DeepSeek）
   │     ├─ agent/tools          5 个工具 + SQL / Python 守卫
   │     └─ services/sandbox     Docker 沙箱（失败降级子进程）
   ├─ agent/events               每个 run 一个广播队列，SSE 从队列消费
   └─ services/evaluator         4 组配置串行评测 + Markdown 报表
   ▼
SQLite
   ├─ app.db                     元数据（用户/数据集/会话/运行/步骤/产物/评测）
   └─ data/datasets/{id}.db      每个数据集一个只读查询库（表名固定 t_data）
```

**双层内核**：`planner.py` 先做一次独立 LLM 调用生成 3-5 步中文计划（仅作参考），`runner.py` 再进入严格 JSON 输出的 ReAct 循环：`thought → action → observation`，每一步落库并广播。

**运行链路**：`POST /analysis/run` 立即返回 `run_id` → 后台线程执行 → `GET /analysis/runs/{id}/stream` 先从数据库回放历史事件，再接实时事件，因此刷新页面不丢内容。

## 二、快速开始

### 方式 A：Docker Compose（推荐）

```bash
cp .env.example .env
# 编辑 .env，至少填写 LLM_API_KEY（DeepSeek 控制台申请）
docker compose up -d --build
```

- 前端：http://localhost:8080
- 后端：http://localhost:8000/health
- `sandbox-image` 服务会构建 `data-agent-sandbox:latest` 后立即退出，属正常现象。

### 方式 B：本地开发

```bash
# 1. 后端
cd backend
python -m venv .venv
.venv/Scripts/activate          # Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
cp ../.env.example ../.env      # 填写 LLM_API_KEY
uvicorn app.main:app --reload --port 8000

# 2. 前端（另开终端）
cd frontend
npm install
npm run dev                     # http://localhost:5173，/api 已代理到 8000
```

没有模型密钥时系统仍可启动，发起分析会返回明确中文错误“未配置模型服务密钥”。

**演示数据**：把 `eval/sales_sample.csv` 上传为数据集即可复现分析流程；`eval/dataset.sample.csv` 是 10 条评测用例。

## 三、环境变量

| 变量 | 默认值 | 说明 |
|---|---|---|
| `JWT_SECRET` | please-change-this-secret | JWT 签名密钥，生产必须替换 |
| `JWT_EXPIRE_MINUTES` | 10080 | Token 有效期（分钟） |
| `LLM_BASE_URL` | https://api.deepseek.com/v1 | OpenAI 兼容地址 |
| `LLM_API_KEY` | 空 | 模型密钥，仅从环境变量读取 |
| `LLM_MODEL` | deepseek-chat | 模型名 |
| `LLM_TEMPERATURE` / `LLM_MAX_TOKENS` / `LLM_TIMEOUT` | 0 / 1024 / 60 | 采样参数与超时（评测要求 temperature=0） |
| `MAX_STEPS` | 10 | ReAct 最大步数 |
| `MAX_RETRY_PER_TOOL` | 2 | 同一工具连续失败阈值 |
| `TOOL_TIMEOUT` | 30 | 单次沙箱执行超时（秒） |
| `REQUIRE_CONFIRM` | false | 全局开启人工确认 |
| `PLAN_FIRST` / `SELF_HEAL` | true / true | 默认是否先规划、是否允许自愈（可被单次请求覆盖） |
| `SANDBOX_MODE` | docker | docker / subprocess |
| `SANDBOX_IMAGE` | data-agent-sandbox:latest | 沙箱镜像 |
| `SANDBOX_MEMORY` / `SANDBOX_CPUS` / `SANDBOX_PIDS_LIMIT` | 512m / 1 / 128 | 容器资源限制 |
| `DATA_DIR` | ./data | 上传、数据集、沙箱目录 |
| `METADATA_DB` | ./app.db | 元数据库路径 |
| `JUDGE_MODEL` | deepseek-chat | 评测 judge 模型（固定提示词、temperature=0） |

## 四、接口列表（前缀 `/api/v1`，统一 `{code,message,data}`）

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/auth/register` | 注册 `{email,password}` |
| POST | `/auth/login` | 登录，返回 `{access_token,token_type}` |
| GET | `/auth/me` | 当前用户 |
| POST | `/datasets` | multipart：`file` + `name`，仅 .csv/.xlsx |
| GET | `/datasets` | 数据集列表 |
| GET | `/datasets/{id}` | 详情（行数、列信息） |
| GET | `/datasets/{id}/preview?limit=100` | 前 N 行 |
| DELETE | `/datasets/{id}` | 删除数据集及文件 |
| POST | `/analysis/run` | `{dataset_id,session_id?,question,plan_first?,self_heal?,require_confirm?}` → `{run_id}` |
| GET | `/analysis/runs/{id}/stream` | SSE 运行事件（断线重连自动回放） |
| GET | `/analysis/runs/{id}` | 运行详情（steps/artifacts/plan/usage） |
| POST | `/analysis/runs/{id}/confirm` | `{approve,feedback?}` 人工确认 |
| POST | `/analysis/runs/{id}/cancel` | 取消运行 |
| GET | `/sessions?dataset_id=1` | 会话列表（最近问题/状态） |
| GET | `/sessions/{id}` | 会话详情（历史 runs） |
| DELETE | `/sessions/{id}` | 删除会话（级联删除运行） |
| POST | `/eval/cases/import` | multipart：`file`（CSV）+ `dataset_id` |
| GET | `/eval/cases?dataset_id=1` | 用例列表 |
| POST | `/eval/run` | `{dataset_id,configs?}`，默认 4 组配置 |
| GET | `/eval/runs?dataset_id=1` | 评测记录 |
| GET | `/eval/runs/{id}` | 明细与汇总 |
| GET | `/eval/runs/{id}/export` | 导出 Markdown 报表 |

SSE 事件类型：`run_started`、`plan`、`step`、`step_result`、`artifact`、`awaiting_confirm`、`final`、`error`、`run_cancelled`。

## 五、工具与守卫

| 工具 | 入参 | 说明 |
|---|---|---|
| `list_tables` | `{}` | 固定返回 `t_data` 与行数 |
| `describe_table` | `{table}` | 仅允许 `t_data`，返回列类型与 3 行样例 |
| `run_sql` | `{sql}` | 只读、单语句、返回最多 50 行，`row_count` 为真实总数 |
| `run_python` | `{code}` | 沙箱执行，收集 `OUTPUT_DIR/chart_*.json` 与文件产物 |
| `finish` | `{answer,key_points}` | 结束并输出 Markdown 结论 + 2-5 条要点 |

**SQL 守卫**：先剥离注释与字符串字面量，再校验首关键字属于 `SELECT/WITH/PRAGMA table_info/EXPLAIN`，拒绝写关键字与多语句，只读 URI 打开数据库，外层自动加 `LIMIT 5000`。

**Python 守卫**：`ast` 遍历限制导入模块（仅 pandas/numpy/json/math/statistics/datetime），禁止 `eval/exec/__import__/compile`，`open` 写模式只允许指向 `OUTPUT_DIR`。沙箱通过 preamble 注入 `INPUT_DIR`（只读数据目录）与 `OUTPUT_DIR`，网络被容器 `--network none` 关闭。

> 实现说明：为支持 `heal_rate` 指标，`agent_steps` 在规格字段外增加 `healed`（0/1）标记；其余表结构与规格书一致。

## 六、沙箱说明与安全提示

- **Docker 模式（默认）**：`--network none --memory 512m --cpus 1 --pids-limit 128`，数据目录只读挂载 `/data/input`，产物目录挂载 `/data/output`，脚本只读挂载 `/data/script.py`。
- **降级子进程**：Docker 不可用（或镜像/守护进程异常）时，自动改为 `subprocess.run([sys.executable, "-I", script])`，结果中标记 `mode=subprocess`，界面上能看到。
- ⚠️ **子进程模式不是安全沙箱，仅用于本地演示**。它会执行模型生成的代码，只能运行在可信环境。
- ⚠️ Docker 模式依赖宿主机 Docker，后端容器需要挂载 `/var/run/docker.sock`，生产环境必须替换为独立执行服务（如 gVisor / Firecracker / 独立 worker）。
- 容器内后端把宿主机路径传给 Docker 时可能不可见，此时会自动降级为子进程；这是 compose 演示环境的已知限制。

## 七、评测

### 7.1 内置评测（页面 / `/eval`）

- 用例 CSV 列：`question,expected_keywords,expected_chart,difficulty`；关键词用 `|` 分隔，命中率 ≥ 0.6 视为答案正确。
- 默认 4 组配置：`plan_first` × `self_heal` 的开/关组合，串行执行，单条超时 120 秒。
- 指标：`success_rate`、`avg_steps`、`sql_error_rate`、`heal_rate`、`chart_rate`、`avg_latency_ms`、`p95_latency_ms`、`avg_tokens`。
- 报表：4 组配置对比表 + 失败用例明细，前端“导出 Markdown 报表”按钮下载。

### 7.2 任务包评测（`eval_package/Agent/run_eval.py`）

按 `评测任务包/02-Agent评测任务.md` 的口径实现，走真实 HTTP + LLM judge：

```bash
# 先在项目根目录启动后端（示例端口 8010）
python eval_package/Agent/run_eval.py \
  --base-url http://127.0.0.1:8010/api/v1 \
  --csv eval_package/Agent/sales_sample.csv \
  --cases eval_package/Agent/测试集-20题.csv \
  --out eval_package/Agent/results \
  --limit 3          # 先小样；去掉 --limit 跑全量
```

- 自动核对第 5 节事实表（21 项），不一致直接退出；
- 4 组配置共用同一个数据集 `eval_sales`；
- judge 用固定提示词、`temperature=0`，异常时用关键词命中率 ≥0.5 兜底；
- 输出：4 个明细 CSV、`summary.csv`、`report.md`；
- `plan_first` / `self_heal` 通过 `POST /analysis/run` 按请求覆盖，并写入 `agent_runs.config_json` 便于追溯。

## 八、测试

```bash
cd backend
pytest -q
```

覆盖：Agent JSON 解析（合法/带多余文本/字段缺失/非法 JSON）、SQL 守卫（放行、写操作、注释绕过、多语句、大小写混写）、工具层（表名限定、SQL 错误提示、Python 产物收集、stdout 截断、导入与写文件拦截）。

## 九、里程碑验收记录

| 里程碑 | 验收方式 | 结果 |
|---|---|---|
| M0 骨架 | `curl http://127.0.0.1:8000/health` 返回 `{"status":"ok"}`；重启后表仍在 | 通过 |
| M1 鉴权与上传 | 注册/登录，上传 1000 行 CSV，`preview` 返回前 100 行且列类型/样例正确 | 通过（100 行、total=1000，脏列名清洗为 `a/a_2/col_2/a_3`） |
| M2 工具与沙箱 | `pytest` 覆盖守卫与产物收集；`DROP TABLE` 被拒绝；chart 产物入库 | 通过（37 个单测，手动 run_sql/run_python 验证） |
| M3 Agent 内核 | 对样例数据提问“哪个月销售额最低”，6 步内给出带数值结论，时间线完整 | 通过（6 步、plan 4 条、chart 1 个、重连回放一致） |
| M4 自愈与前端 | 故意使用不存在的列后自动改正并成功；取消运行可用；浏览器全流程无控制台报错 | 通过（第 3 步报错 healed=1；浏览器全链路 0 console error） |
| M5 确认与评测 | 开启确认后每次工具调用暂停；10 条用例 × 4 组配置生成报表 | 通过（暂停 6 次；40/40 结果，报表可下载） |
| M6 部署与文档 | 按 README 一次启动；bad-cases 记录 5 条以上 | 通过（compose 三服务，bad-cases 8 条；本机无 Docker，未实跑容器） |

M3/M4 的模型相关验收如果本机没有 `LLM_API_KEY`，可先用 `backend` 本地 mock 服务完成链路验证（见 `docs/bad-cases.md` 中的记录），配置真实密钥后行为一致。

## 十、已知局限

1. 子进程沙箱模式不是真正的安全隔离，仅用于本地演示；
2. Docker 沙箱依赖宿主机 Docker，后端容器需要挂载 docker socket，生产环境需替换为独立执行服务；
3. 只支持单表分析，不支持多表 JOIN 推导；
4. SQL 方言为 SQLite，函数与语法与其他数据库存在差异；
5. Agent 生成的结论仍可能出现误读，页面固定展示“分析结果仅供参考”；
6. 评测串行执行，用例多时耗时长。

其他实现细节与真实问题记录见 [docs/bad-cases.md](docs/bad-cases.md)。
