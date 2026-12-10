"""Agent 评测运行器：4 组配置 × N 题，串行执行并生成 4 个明细 + summary.csv + report.md。

用法（在项目根目录）：
    python eval_package/Agent/run_eval.py \
      --base-url http://127.0.0.1:8010/api/v1 \
      --csv eval_package/Agent/sales_sample.csv \
      --cases eval_package/Agent/测试集-20题.csv \
      --out eval_package/Agent/results --limit 3

说明：
- 全程 temperature=0（Agent 侧读取 .env 的 LLM_TEMPERATURE，judge 侧显式传 0）。
- 4 组配置共用同一个数据集，不重复上传。
- 不改生成脚本与测试集，只读取。
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx
import pandas as pd
from dotenv import load_dotenv

SCRIPT_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = SCRIPT_DIR.parents[1]
load_dotenv(PROJECT_ROOT / ".env")

CONFIGS: list[tuple[str, bool, bool]] = [
    ("plan-on_heal-on", True, True),
    ("plan-on_heal-off", True, False),
    ("plan-off_heal-on", False, True),
    ("plan-off_heal-off", False, False),
]

DETAIL_FIELDS = [
    "idx",
    "difficulty",
    "question",
    "expected_answer",
    "status",
    "success",
    "steps",
    "sql_error",
    "healed",
    "chart_created",
    "latency_ms",
    "tokens",
    "answer",
    "failure_reason",
]

SUMMARY_FIELDS = [
    "config",
    "plan_first",
    "self_heal",
    "case_count",
    "success_rate",
    "avg_steps",
    "sql_error_rate",
    "heal_rate",
    "chart_rate",
    "p50_latency_ms",
    "p95_latency_ms",
    "avg_tokens",
    "judge_fail_count",
]

JUDGE_PROMPT = """你是严格的数据分析评分员。请根据【标准答案】判断【模型回答】是否正确。
规则：
1. 结论方向正确且关键数字在合理误差内（±1%），视为正确。
2. 数字允许不同写法（如 1062000 与 106.2万 视为一致）。
3. 回答缺失关键结论或数字明显错误，视为错误。
只输出 JSON：{"score": 1-5, "reason": "一句话理由"}

【标准答案】
{{expected_answer}}

【模型回答】
{{answer}}
"""


class ApiError(RuntimeError):
    """后端业务错误。"""


class Api:
    """带 Token 的轻量 API 客户端。"""

    def __init__(self, base_url: str, timeout: float = 60) -> None:
        self.base_url = base_url.rstrip("/")
        self.client = httpx.Client(timeout=timeout)
        self.token: str | None = None

    def request(self, method: str, path: str, **kwargs: Any) -> Any:
        headers = dict(kwargs.pop("headers", {}))
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        response = self.client.request(
            method, f"{self.base_url}{path}", headers=headers, **kwargs
        )
        try:
            body = response.json()
        except ValueError as exc:
            raise ApiError(f"HTTP {response.status_code}: {response.text[:200]}") from exc
        if response.status_code >= 400 or body.get("code") != 0:
            raise ApiError(body.get("message") or f"HTTP {response.status_code}")
        return body.get("data")


def login_or_register(api: Api, email: str, password: str) -> None:
    """注册（已存在则跳过）并登录。"""
    try:
        api.request("POST", "/auth/register", json={"email": email, "password": password})
        print(f"注册成功：{email}")
    except ApiError as exc:
        print(f"注册跳过（{exc}），尝试直接登录")
    data = api.request("POST", "/auth/login", json={"email": email, "password": password})
    api.token = data["access_token"]
    print("登录成功")


def verify_facts(csv_path: Path) -> None:
    """核对任务包第 5 节的事实表；不一致直接退出。"""
    frame = pd.read_csv(csv_path)
    frame.columns = ["month", "region", "product", "sales", "orders", "returns"]
    frame["year"] = frame["month"].str[:4]
    frame["q"] = frame["month"].str[5:7].astype(int).map(lambda month: (month - 1) // 3 + 1)

    checks: list[tuple[str, float, float, float]] = []

    def add(label: str, actual: float, expected: float, tolerance: float = 0.01) -> None:
        checks.append((label, float(actual), float(expected), tolerance))

    add("行数", len(frame), 288, 0)
    add("列数", frame.shape[1] - 2, 6, 0)
    add("2024 总销售额", frame[frame["year"] == "2024"]["sales"].sum(), 1_044_000)
    add("2025 总销售额", frame[frame["year"] == "2025"]["sales"].sum(), 1_062_000)
    q25 = frame[frame["year"] == "2025"].groupby("q")["sales"].sum()
    for quarter, expected in [(1, 273_000), (2, 243_000), (3, 273_000), (4, 273_000)]:
        add(f"2025 Q{quarter}", q25.get(quarter, 0), expected)
    r25 = frame[frame["year"] == "2025"].groupby("region")["sales"].sum()
    for region, expected in [("华东", 408_000), ("华南", 270_000), ("华北", 240_000), ("西部", 144_000)]:
        add(f"2025 {region}", r25.get(region, 0), expected)
    south25 = frame[(frame["year"] == "2025") & (frame["region"] == "华南")]
    south_q1 = south25[south25["q"] == 1]["sales"].sum()
    south_q2 = south25[south25["q"] == 2]["sales"].sum()
    add("华南 Q1", south_q1, 75_000)
    add("华南 Q2", south_q2, 45_000)
    add("华南 Q2 环比(%)", (south_q2 / south_q1 - 1) * 100, -40, 0.01)
    add("2025 总订单数", frame[frame["year"] == "2025"]["orders"].sum(), 10_620)
    for product, expected in [("产品A", 50), ("产品B", 30), ("产品C", 20)]:
        share = frame[frame["product"] == product]["sales"].sum() / frame["sales"].sum() * 100
        add(f"{product} 占比(%)", share, expected)
    rate25 = frame[frame["year"] == "2025"].groupby("region").apply(
        lambda group: group["returns"].sum() / group["orders"].sum() * 100, include_groups=False
    )
    add("退货率最高区域-华南(%)", rate25.get("华南", 0), rate25.max(), 0.01)
    south_q2_rows = south25[south25["q"] == 2]
    q2_rate = south_q2_rows["returns"].sum() / south_q2_rows["orders"].sum() * 100
    add("华南 Q2 退货率(%)", q2_rate, 12, 0.01)

    failures = [
        (label, actual, expected)
        for label, actual, expected, tolerance in checks
        if abs(actual - expected) > tolerance
    ]
    for label, actual, expected, _tolerance in checks:
        print(f"  [{'OK' if abs(actual - expected) <= 0.01 else 'FAIL'}] {label}: {actual:.4f} / 期望 {expected}")
    if failures:
        print("\n数据事实核对失败，停止评测：")
        for label, actual, expected in failures:
            print(f"  - {label}: 实际 {actual}，期望 {expected}")
        raise SystemExit(1)
    print(f"数据事实核对通过（{len(checks)} 项）\n")


def ensure_dataset(api: Api, csv_path: Path, name: str) -> dict[str, Any]:
    """复用同名数据集，不存在则上传。"""
    datasets = api.request("GET", "/datasets")
    for item in datasets:
        if item["name"] == name:
            if int(item["row_count"]) != 288:
                raise SystemExit(
                    f"已存在数据集「{name}」但行数为 {item['row_count']}，不是 288，停止以免数据不一致"
                )
            print(f"复用已有数据集：id={item['id']}，{item['row_count']} 行")
            return item
    with open(csv_path, "rb") as handle:
        dataset = api.request(
            "POST",
            "/datasets",
            files={"file": (csv_path.name, handle, "text/csv")},
            data={"name": name},
            timeout=120,
        )
    expected_columns = {"月份", "区域", "产品", "销售额", "订单数", "退货数"}
    actual_columns = {column["name"] for column in dataset.get("columns", [])}
    if int(dataset["row_count"]) != 288 or not expected_columns.issubset(actual_columns):
        raise SystemExit(
            f"上传后数据校验失败：row_count={dataset['row_count']}，columns={sorted(actual_columns)}"
        )
    print(f"上传成功：dataset_id={dataset['id']}，{dataset['row_count']} 行，列={sorted(actual_columns)}")
    return dataset


def extract_json(text: str) -> dict[str, Any]:
    """从模型输出中提取 JSON 对象。"""
    if not text:
        return {}
    match = re.search(r"\{.*\}", text, re.S)
    if match:
        try:
            parsed = json.loads(match.group(0))
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass
    score_match = re.search(r'"score"\s*:\s*([1-5])', text)
    if score_match:
        return {"score": int(score_match.group(1)), "reason": ""}
    return {}


class Judge:
    """固定提示词的 LLM judge，temperature=0。"""

    def __init__(self, base_url: str, api_key: str, model: str) -> None:
        self.url = f"{base_url.rstrip('/')}/chat/completions"
        self.api_key = api_key
        self.model = model
        self.client = httpx.Client(timeout=60)

    def score(self, expected: str, answer: str) -> tuple[int | None, str]:
        prompt = JUDGE_PROMPT.replace("{{expected_answer}}", expected).replace(
            "{{answer}}", answer or "（空）"
        )
        last_error = ""
        for _attempt in range(2):
            try:
                response = self.client.post(
                    self.url,
                    headers={"Authorization": f"Bearer {self.api_key}"},
                    json={
                        "model": self.model,
                        "messages": [{"role": "user", "content": prompt}],
                        "temperature": 0,
                        "max_tokens": 300,
                    },
                )
                if response.status_code != 200:
                    raise RuntimeError(f"HTTP {response.status_code}: {response.text[:200]}")
                content = response.json()["choices"][0]["message"]["content"]
                parsed = extract_json(content)
                score = int(parsed.get("score", 0))
                if 1 <= score <= 5:
                    return score, str(parsed.get("reason", ""))[:300]
                last_error = f"返回分数非法：{content[:200]}"
            except Exception as exc:  # noqa: BLE001 judge 失败要兜底而不是中断
                last_error = str(exc)
            time.sleep(1)
        return None, f"judge异常：{last_error}"


def keyword_rate(answer: str | None, expected_keywords: str) -> float:
    """关键词命中率兜底。"""
    keywords = [item.strip() for item in str(expected_keywords or "").split("|") if item.strip()]
    if not keywords:
        return 0.0
    text = (answer or "").lower()
    return sum(1 for keyword in keywords if keyword.lower() in text) / len(keywords)


def start_run(api: Api, dataset_id: int, question: str, plan_first: bool, self_heal: bool) -> int:
    """发起一次 run，失败重试一次。"""
    last_error = ""
    for _attempt in range(2):
        try:
            data = api.request(
                "POST",
                "/analysis/run",
                json={
                    "dataset_id": dataset_id,
                    "question": question,
                    "plan_first": plan_first,
                    "self_heal": self_heal,
                    "require_confirm": False,
                },
            )
            return int(data["run_id"])
        except ApiError as exc:
            last_error = str(exc)
            time.sleep(2)
    raise RuntimeError(f"发起分析失败：{last_error}")


def poll_run(api: Api, run_id: int, timeout: float, interval: float) -> tuple[str, dict[str, Any] | None]:
    """轮询到终态；超时则取消并返回 timeout。"""
    deadline = time.time() + timeout
    detail: dict[str, Any] | None = None
    while time.time() < deadline:
        try:
            detail = api.request("GET", f"/analysis/runs/{run_id}")
        except ApiError:
            time.sleep(interval)
            continue
        if detail.get("status") in {"done", "failed", "cancelled"}:
            return str(detail["status"]), detail
        time.sleep(interval)
    try:
        api.request("POST", f"/analysis/runs/{run_id}/cancel")
    except ApiError:
        pass
    return "timeout", detail


def run_case(
    api: Api,
    judge: Judge,
    dataset_id: int,
    case: dict[str, Any],
    plan_first: bool,
    self_heal: bool,
    args: argparse.Namespace,
) -> dict[str, Any]:
    """执行一条用例并返回明细记录（内部含 judge 信息）。"""
    question = str(case["question"])
    expected_answer = str(case["expected_answer"])
    expected_chart = int(case["expected_chart"])
    started = time.perf_counter()
    run_id = start_run(api, dataset_id, question, plan_first, self_heal)
    status, detail = poll_run(api, run_id, args.timeout, args.poll)
    wall_ms = int((time.perf_counter() - started) * 1000)
    detail = detail or {}

    steps = detail.get("steps") or []
    artifacts = detail.get("artifacts") or []
    answer = detail.get("answer") or ""
    sql_error = any(
        step.get("tool_name") == "run_sql" and step.get("status") == "error" for step in steps
    )
    chart_created = any(artifact.get("type") == "chart" for artifact in artifacts)
    tokens = int(detail.get("prompt_tokens") or 0) + int(detail.get("completion_tokens") or 0)
    latency_ms = int(detail.get("latency_ms") or 0) or wall_ms

    judge_fail = False
    score: int | None = None
    reason = ""
    fallback_pass = False
    hit_rate = keyword_rate(answer, str(case["expected_keywords"]))
    if status == "done":
        score, reason = judge.score(expected_answer, answer)
        if score is None:
            judge_fail = True
            fallback_pass = hit_rate >= 0.5
    judge_ok = score is not None and score >= 4
    success = status == "done" and (judge_ok or (judge_fail and fallback_pass))
    if expected_chart and not chart_created:
        success = False

    if status == "timeout":
        failure_reason = f"超时（{args.timeout:.0f}s）"
    elif status != "done":
        failure_reason = f"运行状态 {status}：{str(detail.get('error') or '')[:200]}"
    elif expected_chart and not chart_created:
        failure_reason = "未产出期望图表"
    elif judge_fail and not fallback_pass:
        failure_reason = f"judge异常且关键词命中率 {hit_rate:.0%} < 50%"
    elif not judge_ok:
        failure_reason = f"judge={score}：{reason}"
    else:
        failure_reason = ""

    return {
        "idx": 0,
        "difficulty": str(case["difficulty"]),
        "question": question,
        "expected_answer": expected_answer,
        "status": status,
        "success": int(bool(success)),
        "steps": len(steps),
        "sql_error": int(bool(sql_error)),
        "healed": int(bool(sql_error and success)),
        "chart_created": int(bool(chart_created)),
        "latency_ms": latency_ms,
        "tokens": tokens,
        "answer": answer,
        "failure_reason": failure_reason,
        "judge_fail": int(bool(judge_fail)),
        "judge_score": score,
        "run_id": run_id,
        "expected_chart": expected_chart,
    }


def percentile(values: list[int], ratio: float) -> int:
    """最近秩法计算分位数。"""
    if not values:
        return 0
    ordered = sorted(values)
    import math

    index = max(0, min(len(ordered) - 1, math.ceil(ratio * len(ordered)) - 1))
    return int(ordered[index])


def summarize(label: str, plan: bool, heal: bool, rows: list[dict[str, Any]]) -> dict[str, Any]:
    """按第 4 节口径汇总一组配置。"""
    total = len(rows)
    successes = [row for row in rows if row["success"]]
    sql_errors = [row for row in rows if row["sql_error"]]
    healed = [row for row in sql_errors if row["success"]]
    charts = [row for row in rows if row["chart_created"]]
    latencies = [row["latency_ms"] for row in rows]
    return {
        "config": label,
        "plan_first": "true" if plan else "false",
        "self_heal": "true" if heal else "false",
        "case_count": total,
        "success_rate": round(len(successes) / total, 4) if total else 0,
        "avg_steps": round(sum(row["steps"] for row in successes) / len(successes), 2)
        if successes
        else 0,
        "sql_error_rate": round(len(sql_errors) / total, 4) if total else 0,
        "heal_rate": round(len(healed) / len(sql_errors), 4) if sql_errors else 0,
        "chart_rate": round(len(charts) / total, 4) if total else 0,
        "p50_latency_ms": percentile(latencies, 0.5),
        "p95_latency_ms": percentile(latencies, 0.95),
        "avg_tokens": int(sum(row["tokens"] for row in rows) / total) if total else 0,
        "judge_fail_count": sum(row["judge_fail"] for row in rows),
    }


def build_report(
    args: argparse.Namespace,
    dataset: dict[str, Any],
    case_count: int,
    summary: list[dict[str, Any]],
    all_rows: dict[str, list[dict[str, Any]]],
    model_name: str,
    judge_model: str,
) -> str:
    """生成 report.md：环境、对比表、结论、失败用例前 10 条。"""
    lines = [
        "# 数据分析 Agent 评测报告",
        "",
        "## 一、评测环境",
        "",
        f"- 时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        f"- 被测模型：{model_name}（temperature=0）",
        f"- Judge 模型：{judge_model}（temperature=0，固定提示词）",
        f"- 数据集：{dataset['name']}，{dataset['row_count']} 行，{dataset['column_count']} 列",
        f"- 用例数：{case_count} 条，配置数：{len(summary)} 组",
        f"- 后端地址：{args.base_url}",
        "",
        "## 二、4 组配置对比",
        "",
        "| 配置 | 规划 | 自愈 | 成功率 | 平均步数 | SQL 报错率 | 自愈率 | 图表率 | P95 延迟 | 平均 token |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for row in summary:
        lines.append(
            "| {config} | {plan} | {heal} | {sr:.1%} | {steps} | {sql:.1%} | {heal_rate:.1%} | "
            "{chart:.1%} | {p95:.1f} s | {tokens} |".format(
                config=row["config"],
                plan="开" if row["plan_first"] == "true" else "关",
                heal="开" if row["self_heal"] == "true" else "关",
                sr=row["success_rate"],
                steps=row["avg_steps"],
                sql=row["sql_error_rate"],
                heal_rate=row["heal_rate"],
                chart=row["chart_rate"],
                p95=row["p95_latency_ms"] / 1000,
                tokens=row["avg_tokens"],
            )
        )

    by_config = {row["config"]: row for row in summary}
    plan_on = (by_config["plan-on_heal-on"]["success_rate"] + by_config["plan-on_heal-off"]["success_rate"]) / 2
    plan_off = (by_config["plan-off_heal-on"]["success_rate"] + by_config["plan-off_heal-off"]["success_rate"]) / 2
    heal_on = (by_config["plan-on_heal-on"]["success_rate"] + by_config["plan-off_heal-on"]["success_rate"]) / 2
    heal_off = (by_config["plan-on_heal-off"]["success_rate"] + by_config["plan-off_heal-off"]["success_rate"]) / 2
    best = max(summary, key=lambda item: (item["success_rate"], -item["p95_latency_ms"]))
    sql_rates = [row["sql_error_rate"] for row in summary]
    heal_rates = [row["heal_rate"] for row in summary]
    steps_plan_on = (by_config["plan-on_heal-on"]["avg_steps"] + by_config["plan-on_heal-off"]["avg_steps"]) / 2
    steps_plan_off = (by_config["plan-off_heal-on"]["avg_steps"] + by_config["plan-off_heal-off"]["avg_steps"]) / 2

    lines.extend(
        [
            "",
            "## 三、结论",
            "",
            f"- **规划**：开启后平均成功率 {plan_on:.1%}，关闭时 {plan_off:.1%}，"
            f"差值 **{(plan_on - plan_off) * 100:+.1f} 个百分点**；"
            f"平均步数 {steps_plan_on:.2f} → {steps_plan_off:.2f}。",
            f"- **自愈**：开启后平均成功率 {heal_on:.1%}，关闭时 {heal_off:.1%}，"
            f"差值 **{(heal_on - heal_off) * 100:+.1f} 个百分点**；"
            f"SQL 报错率 {min(sql_rates):.1%}–{max(sql_rates):.1%}，自愈率最高 {max(heal_rates):.1%}。",
            f"- **最优配置**：`{best['config']}`，成功率 {best['success_rate']:.1%}，"
            f"P95 延迟 {best['p95_latency_ms'] / 1000:.1f} s，平均 {best['avg_tokens']} tokens。",
            f"- **图表任务**：整体图表产出率 "
            f"{sum(row['chart_rate'] for row in summary) / len(summary):.1%}（含无需图表的用例）。",
            "",
            "> 注：`avg_steps` 仅统计成功 run 的工具调用次数；P50/P95 与平均 token 统计全部 run。",
            ">",
            "> 口径说明：`heal_rate` 仅在出现 `run_sql` 报错时统计；若 SQL 报错率为 0，自愈效果可能只体现在成功率（其他工具失败恢复），需结合明细判断。",
            "",
            "## 四、失败用例（前 10 条）",
            "",
        ]
    )
    failures: list[tuple[str, dict[str, Any]]] = []
    for label, rows in all_rows.items():
        for row in rows:
            if not row["success"]:
                failures.append((label, row))
    if not failures:
        lines.append("本次评测没有失败用例。")
    for label, row in failures[:10]:
        lines.extend(
            [
                f"### {label} · {row['question']}",
                "",
                f"- 期望：{row['expected_answer']}",
                f"- 实际：{(row['answer'] or '（空）')[:300]}",
                f"- 失败原因：{row['failure_reason']}",
                "",
            ]
        )
    if len(failures) > 10:
        lines.append(f"（其余 {len(failures) - 10} 条失败用例见各配置明细 CSV。）")
    return "\n".join(lines) + "\n"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Agent 4 组配置评测运行器")
    parser.add_argument("--base-url", default="http://127.0.0.1:8000/api/v1")
    parser.add_argument("--email", default="eval_agent@example.com")
    parser.add_argument("--password", default="eval123456")
    parser.add_argument("--csv", default=str(SCRIPT_DIR / "sales_sample.csv"))
    parser.add_argument("--cases", default=str(SCRIPT_DIR / "测试集-20题.csv"))
    parser.add_argument("--out", default=str(SCRIPT_DIR / "results"))
    parser.add_argument("--dataset-name", default="eval_sales")
    parser.add_argument("--limit", type=int, default=0, help="每组只跑前 N 题，0 表示全量")
    parser.add_argument("--poll", type=float, default=2.0)
    parser.add_argument("--timeout", type=float, default=180)
    parser.add_argument("--sleep", type=float, default=1.0)
    parser.add_argument("--model-name", default=os.getenv("LLM_MODEL", "unknown"))
    parser.add_argument("--judge-model", default=os.getenv("JUDGE_MODEL", os.getenv("LLM_MODEL", "unknown")))
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    api_key = os.getenv("LLM_API_KEY", "").strip()
    judge_base = os.getenv("LLM_BASE_URL", "https://api.deepseek.com/v1").strip()
    if not api_key:
        print("未配置 LLM_API_KEY，无法调用被测模型与 judge，退出。")
        raise SystemExit(2)

    csv_path = Path(args.csv).resolve()
    cases_path = Path(args.cases).resolve()
    out_dir = Path(args.out).resolve()
    if not csv_path.exists() or not cases_path.exists():
        print(f"文件不存在：{csv_path} / {cases_path}")
        raise SystemExit(2)

    print("== 步骤 1：核对数据事实表 ==")
    verify_facts(csv_path)

    cases = pd.read_csv(cases_path)
    required = {"difficulty", "question", "expected_answer", "expected_keywords", "expected_chart"}
    if not required.issubset(set(cases.columns)):
        print(f"测试集缺少列：{required - set(cases.columns)}")
        raise SystemExit(2)
    if args.limit > 0:
        cases = cases.head(args.limit)
    cases = cases.reset_index(drop=True)
    case_rows: list[dict[str, Any]] = cases.to_dict(orient="records")
    print(f"用例数：{len(case_rows)}（--limit={args.limit}）\n")

    api = Api(args.base_url)
    login_or_register(api, args.email, args.password)
    dataset = ensure_dataset(api, csv_path, args.dataset_name)
    dataset_id = int(dataset["id"])

    judge = Judge(judge_base, api_key, args.judge_model)
    out_dir.mkdir(parents=True, exist_ok=True)
    all_rows: dict[str, list[dict[str, Any]]] = {}
    summary: list[dict[str, Any]] = []

    for label, plan_first, self_heal in CONFIGS:
        print(f"\n===== 配置 {label}：plan_first={plan_first}, self_heal={self_heal} =====")
        rows: list[dict[str, Any]] = []
        detail_path = out_dir / f"{label}.csv"
        with open(detail_path, "w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=DETAIL_FIELDS)
            writer.writeheader()
            for index, case in enumerate(case_rows, start=1):
                result: dict[str, Any] | None = None
                for attempt in range(2):
                    try:
                        candidate = run_case(
                            api, judge, dataset_id, case, plan_first, self_heal, args
                        )
                    except Exception as exc:  # noqa: BLE001 单条失败不阻塞整轮
                        print(f"  [{index}/{len(cases)}] 异常（第 {attempt + 1} 次）：{exc}", flush=True)
                        time.sleep(2)
                        continue
                    result = candidate
                    if candidate["status"] == "done":
                        break
                    if attempt == 0:
                        print(
                            f"  [{index}/{len(cases)}] status={candidate['status']}，重试 1 次",
                            flush=True,
                        )
                if result is None:
                    result = {
                        "idx": index,
                        "difficulty": str(case["difficulty"]),
                        "question": str(case["question"]),
                        "expected_answer": str(case["expected_answer"]),
                        "status": "failed",
                        "success": 0,
                        "steps": 0,
                        "sql_error": 0,
                        "healed": 0,
                        "chart_created": 0,
                        "latency_ms": 0,
                        "tokens": 0,
                        "answer": "",
                        "failure_reason": "多次发起/轮询失败",
                        "judge_fail": 0,
                        "judge_score": None,
                        "run_id": None,
                        "expected_chart": int(case["expected_chart"]),
                    }
                result["idx"] = index
                rows.append(result)
                writer.writerow({field: result[field] for field in DETAIL_FIELDS})
                handle.flush()
                judge_text = "judge故障" if result["judge_fail"] else f"judge={result['judge_score']}"
                print(
                    f"  [{index}/{len(cases)}] status={result['status']} success={result['success']} "
                    f"{judge_text} steps={result['steps']} latency={result['latency_ms'] / 1000:.1f}s "
                    f"sql_error={result['sql_error']} chart={result['chart_created']}",
                    flush=True,
                )
                time.sleep(args.sleep)
        all_rows[label] = rows
        summary.append(summarize(label, plan_first, self_heal, rows))

    summary_path = out_dir / "summary.csv"
    with open(summary_path, "w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=SUMMARY_FIELDS)
        writer.writeheader()
        writer.writerows(summary)

    report = build_report(
        args, dataset, len(cases), summary, all_rows, args.model_name, args.judge_model
    )
    report_path = out_dir / "report.md"
    report_path.write_text(report, encoding="utf-8")

    print("\n===== 汇总 =====")
    for row in summary:
        print(
            f"{row['config']}: success={row['success_rate']:.1%} steps={row['avg_steps']} "
            f"sql_error={row['sql_error_rate']:.1%} heal={row['heal_rate']:.1%} "
            f"chart={row['chart_rate']:.1%} p95={row['p95_latency_ms']}ms tokens={row['avg_tokens']}"
        )
    print(f"\n输出目录：{out_dir}")
    print(f"- {summary_path.name}")
    print(f"- {report_path.name}")
    print("- " + " / ".join(f"{label}.csv" for label, _p, _h in CONFIGS))


if __name__ == "__main__":
    main()
