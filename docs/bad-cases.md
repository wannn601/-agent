# Bad Case 记录

> 记录开发与联调过程中真实复现过的问题：现象、根因、改法。
> 涉及模型行为的条目使用本地 OpenAI 兼容 mock 服务复现（`LLM_BASE_URL` 指向 mock），链路与真实 DeepSeek 一致。

## 1. 模型把 JSON 包在 Markdown 代码块里，解析直接失败

- **问题**：请 Agent 分析“哪个月销售额最低”，第一步就报 `模型输出无法解析`。
- **现象**：模型返回
  ````text
  好的，我先查看数据结构：
  ```json
  {"thought": "先看表结构", "action": "describe_table", "action_input": {"table": "t_data"}}
  ```
  ````
  `json.loads` 对整段文本抛 `JSONDecodeError`，运行标记 failed。
- **原因**：严格 `json.loads(全文)` 无法处理代码块与前后解释文字，而提示词只能降低概率、不能保证模型遵守。
- **改法**：`parser.extract_json_object` 增加三级容错：先尝试 ```json 代码块，再尝试全文，最后用括号平衡扫描提取第一个 JSON 对象；仍失败则追加一条纠正消息重试一次，第二次失败才终止。单测覆盖“合法、带多余文本、代码块、字段缺失、非法 JSON”。

## 2. 模型用了不存在的列名，SQL 直接失败

- **问题**：“销售额下滑的主要原因是什么？”在第 2 步失败。
- **现象**：`run_sql` 返回 `no such column: sales_amount`，模型下一轮又写同样的 SQL，最终步数耗尽。
- **原因**：① 报错只回传 SQLite 原始文本，模型不知道有哪些列；② 模型没有“同一个错误不要重复”的反馈。
- **改法**：
  1. `run_sql` 的错误信息拼接 `可用列：月份、区域、销售额、数量、成本` 与修正提示；
  2. 观测结果作为 Observation 回填，`self_heal=true` 时继续迭代；
  3. 统计同一工具连续失败次数，达到 `MAX_RETRY_PER_TOOL=2` 时注入“请换一种方式或调用 finish 说明原因”；
  4. 后续同工具成功时，把先前失败步骤标记 `healed=1`，用于评测的 `heal_rate`。
- **验证**：mock 第一次返回 `sales_amount`，第二次返回 `SUM(销售额)`，run 成功且步骤 2 的 `healed=true`；`self_heal=false` 时同一用例直接 failed，成功率对比可见差异。

## 3. 图表写到了脚本同目录，产物区一直为空

- **问题**：Agent 说“已生成图表”，右侧产物区没有图。
- **现象**：`run_python` 成功，stdout 正常，但 `artifacts=[]`。检查沙箱目录发现 `chart_1.json` 在会话根目录，不在 `output/` 下。
- **原因**：模型按习惯 `open("chart_1.json", "w")`，而沙箱只收集 `OUTPUT_DIR` 下的 `chart_*.json`，两处约定不一致。
- **改法**：
  1. 沙箱执行前注入 `INPUT_DIR` / `OUTPUT_DIR` 常量；
  2. 系统提示词给出完整 ECharts JSON 示例，并明确“写入 `OUTPUT_DIR + "/chart_1.json"`”；
  3. Python 守卫把 `open(..., "w")` 限制在 `OUTPUT_DIR`/`output/` 路径内，提前拦截错误写法；
  4. 收集时校验 `option` 为对象且含 `series`，不合规文件跳过并在结果里给出 warning。

## 4. 沙箱里读不到数据：相对路径全部失效

- **问题**：`run_python` 里 `pandas.read_csv("sales.csv")` 报 `FileNotFoundError`。
- **现象**：子进程模式 cwd 是本次步骤目录，Docker 模式数据被挂载到 `/data/input`，模型猜的相对路径在两种模式下都不对。
- **原因**：执行目录与数据目录分离，提示词没有告诉模型数据在哪里。
- **改法**：工具执行前把数据集原始文件复制为 `input/data.csv`（保留扩展名），沙箱 preamble 暴露 `INPUT_DIR`，系统提示词写明 `pandas.read_csv(INPUT_DIR + "/data.csv")`；报错信息里也带“检查 INPUT_DIR”提示。

## 5. 刷新页面后时间线重复，同一个步骤出现两次

- **问题**：分析进行中刷新浏览器，重新连上 SSE 后步骤卡片重复。
- **现象**：SSE 先回放数据库历史，队列里还压着连接前产生的实时事件，同一步骤被推两遍。
- **原因**：回放与实时流没有去重，客户端按事件追加。
- **改法**：连接时先订阅队列再读库；回放后记录 `plan_sent`、`max_step`、已完成的 `(step_index, tool_name)`、`artifact_ids`，实时事件命中这些标记就丢弃。前端同时按 `step_index` upsert，双重保险。

## 6. 中文路径导致数据集查询打不开

- **问题**：数据目录位于 `F:\RAG知识库问答系统\data-agent\data\datasets\1.db`，预览接口报 `unable to open database file`。
- **现象**：`sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)` 在 Windows + 非 ASCII 路径下失败。
- **原因**：手拼 URI 未做百分号编码，反斜杠与中文被 SQLite 当成非法 URI。
- **改法**：统一用 `Path(path).resolve().as_uri()` 生成 `file:///...`，再追加 `?mode=ro`；数据集预览、`list_tables`、`describe_table`、`run_sql` 全部复用 `sqlite_uri()`。

## 7. 子进程沙箱 stdout 乱码，中文列名读不出来

- **问题**：`run_python` 的 stdout 显示 `��`，按列名取数报 KeyError。
- **现象**：Windows 下子进程默认 GBK 输出，父进程按 UTF-8 解码；同理 `print` 中文时也乱码。
- **原因**：降级模式使用 `-I` 隔离启动，`PYTHONIOENCODING` 被忽略。
- **改法**：preamble 里 `sys.stdout.reconfigure(encoding="utf-8")`（失败静默），父进程 `text=True, encoding="utf-8", errors="replace"`；脚本文件统一 UTF-8 写入。Docker 镜像同样设置 `PYTHONIOENCODING=utf-8`。

## 8. Docker 不可用时整条分析链路卡死

- **问题**：开发机没装 Docker，`run_python` 直接超时/异常，Agent 无法继续。
- **现象**：`docker run` 抛 `FileNotFoundError`，工具报“沙箱启动失败”。
- **原因**：只实现了 Docker 模式，没有降级路径。
- **改法**：启动前缓存检测 `docker info`；不可用自动切子进程；`docker run` 返回 125（守护进程/镜像问题）也降级重跑，并在结果与界面标记 `mode=subprocess`。README 明确提示子进程模式不是安全隔离。

---

## 附：Bad Case 模板（新增案例时复制）

> 以上 8 条为开发/联调中已记录案例；后续新问题按下面模板继续追加。

### BC-XXX：一句话标题

- **问题**：在什么任务/场景下出现（附问题原文）。
- **现象**：用户看到什么、时间线/事件/日志是什么、是否可稳定复现。
- **原因**：根因归类（模型行为 / 提示词 / 工具守卫 / 沙箱 / SSE / 前端 / 评测）。
- **改法**：改了哪一层、关键函数或配置项。
- **验证**：复现步骤、修复后的观测结果（步骤号、`healed`、成功率等）。
