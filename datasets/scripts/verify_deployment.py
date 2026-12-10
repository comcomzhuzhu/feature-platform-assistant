"""部署环境验证一键脚本（任务卡 H）。

默认只读；只有 ``switch`` 或 ``all --apply-config --yes`` 才会改
``.env.production`` 并重启 app/ai-service。评测走内部 eval 通道，
不依赖飞书机器人；评测会话统一 ``eval:verify-*`` 前缀，T3 会排除。

在部署机仓库目录执行（Python 3.6+，仅标准库）：

    python3 datasets/scripts/verify_deployment.py preflight
    python3 datasets/scripts/verify_deployment.py all --eval-ok \
        --apply-config --yes --limit 10 --parallel 5

子命令：
    preflight   只读检查部署版本、配置、DB 时钟
    eval        跑一批金标（需 --eval-ok）
    compare     比对 off/on 两份报告
    t2          评测入口触发 HANDOFF，查 outbox（需 --eval-ok）
    t3          生产非 eval 窗口 error_code 复算（只读）
    t4          抓 /metrics 并算 bucket 上界 P95（只读）
    switch      改开关并重启（需 --yes）
    all         按 T1→T5→T4→T2→T3→T6 顺序执行
"""

import argparse
import concurrent.futures
import datetime
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]


def _detect_env_file():
    for name in (".env.production", ".env.product", ".env.product.txt"):
        path = REPO / name
        if path.is_file():
            return path
    return REPO / ".env.production"


ENV_FILE = _detect_env_file()
GOLD_FILE = REPO / "datasets" / "gold" / "gold_qa.jsonl"
REPORT_DIR = REPO / "qoder"

BASE_URL = "http://127.0.0.1:8000"
METRICS_URL = "http://127.0.0.1:8100/metrics"
SWITCH_KEY = "AGENT_UNDERSTAND_ROUTING_ENABLED"
DEFAULT_TIMEOUT = 30
POLL_INTERVAL = 2
POLL_TIMEOUT = 180
EVAL_TERMINAL = ("COMPLETED", "FAILED", "CANCELLED", "SUPERSEDED")
FAILURE_STATUSES = ("FAILED", "EXPIRED", "CANCELLED")
EXISTENCE_EVIDENCE = ("CATALOG_RECORD", "CATALOG_COVERAGE")
HISTOGRAM_BUCKETS = (
    0.05,
    0.1,
    0.25,
    0.5,
    1.0,
    2.0,
    3.0,
    5.0,
    8.0,
    12.0,
    20.0,
    30.0,
)
# 与 deploy.sh 保持一致：显式 env 文件与 compose 文件，避免 up 重建时丢配置。
COMPOSE = [
    "docker",
    "compose",
    "--env-file",
    str(ENV_FILE),
    "-f",
    str(REPO / "docker-compose.yml"),
]

_METRIC_RE = re.compile(
    r"^(?P<name>[a-zA-Z_:][a-zA-Z0-9_:]*)"
    r"(?:\{(?P<labels>[^}]*)\})?\s+(?P<value>[0-9.eE+-]+)$"
)
_LE_RE = re.compile(r'le="([^"]+)"')
_DEPLOY_TIME_RE = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$")


def _fail(message):
    raise SystemExit(message)


def env_value(key):
    """从 .env.production 读取一个键；不打印值。"""
    for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
        if line.startswith(key + "="):
            value = line.split("=", 1)[1].strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                value = value[1:-1]
            return value
    _fail("缺少 %s（请检查 .env.production）" % key)


def run_cmd(args, input_text=None, check=True):
    process_env = os.environ.copy()
    process_env["APP_ENV_FILE"] = str(ENV_FILE)
    proc = subprocess.run(
        args,
        cwd=str(REPO),
        input=input_text,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        universal_newlines=True,
        env=process_env,
    )
    if check and proc.returncode != 0:
        _fail("命令失败：%s\n%s" % (" ".join(args), proc.stderr.strip()[:500]))
    return proc


def compose_cmd(*args):
    return COMPOSE + list(args)


def safe_cmd(args):
    """可选命令：缺失时返回说明，不中断预检。"""
    try:
        return run_cmd(args).stdout.strip()
    except Exception as exc:  # noqa: BLE001
        return "unavailable: %s" % exc


def psql_json(sql):
    """执行只读 SQL；SQL 必须返回一行 JSON（json_agg）。"""
    cmd = compose_cmd(
        "exec",
        "-T",
        "db",
        "sh",
        "-lc",
        'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -t -A',
    )
    proc = run_cmd(cmd, input_text=sql)
    text = proc.stdout.strip()
    if not text:
        return []
    indexes = [index for index in (text.find("["), text.find("{")) if index >= 0]
    start = min(indexes) if indexes else 0
    return json.loads(text[start:])


def http_json(method, path, payload=None, token=None, timeout=DEFAULT_TIMEOUT):
    data = None
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(BASE_URL + path, data=data, method=method)
    if token:
        request.add_header("Authorization", "Bearer " + token)
    if data is not None:
        request.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = response.read().decode("utf-8")
            return json.loads(body) if body else {}
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", "replace")
        raise RuntimeError(
            "HTTP %s %s -> %s: %s" % (method, path, exc.code, body[:300])
        )


def fetch_metrics(token, retries=15):
    last_error = None
    for _ in range(retries):
        request = urllib.request.Request(
            METRICS_URL, headers={"Authorization": "Bearer " + token}
        )
        try:
            with urllib.request.urlopen(request, timeout=DEFAULT_TIMEOUT) as response:
                return response.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            if exc.code in (401, 403):
                raise RuntimeError("/metrics 鉴权失败：HTTP %s" % exc.code)
            last_error = exc
        except Exception as exc:  # noqa: BLE001
            last_error = exc
        time.sleep(2)
    raise RuntimeError("/metrics 不可达：%s" % last_error)


def parse_rfc3339(value):
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1]
    if "." in text:
        text = text.split(".", 1)[0]
    return datetime.datetime.strptime(text, "%Y-%m-%dT%H:%M:%S")


def app_started_at():
    container_id = run_cmd(compose_cmd("ps", "-q", "app")).stdout.strip().splitlines()[0]
    raw = run_cmd(
        ["docker", "inspect", "-f", "{{.State.StartedAt}}", container_id]
    ).stdout.strip()
    return parse_rfc3339(raw).strftime("%Y-%m-%d %H:%M:%S")


def wait_url(url, retries=30, timeout=2):
    for _ in range(retries):
        try:
            with urllib.request.urlopen(url, timeout=timeout) as response:
                if response.status == 200:
                    return
        except Exception:  # noqa: BLE001
            pass
        time.sleep(2)
    _fail("%s 在等待窗口内未就绪" % url)


def wait_health(retries=30):
    wait_url(BASE_URL + "/healthz", retries=retries)


def wait_ai_health(retries=60):
    wait_url("http://127.0.0.1:8100/healthz", retries=retries)


def preflight():
    token = env_value("INTERNAL_SERVICE_TOKEN")
    info = {
        "git_head": safe_cmd(["git", "log", "-1", "--oneline"]),
        "compose_ps": run_cmd(compose_cmd("ps")).stdout.strip(),
        "code_has_retry_code": run_cmd(
            compose_cmd(
                "exec",
                "-T",
                "app",
                "python",
                "-c",
                "import inspect, feature_assistant.services.run_service as m; "
                "print('LEASE_EXPIRED_RETRYING' in "
                "inspect.getsource(m.RunService.expire_stale_runs))",
            )
        ).stdout.strip(),
        "ai_settings": run_cmd(
            compose_cmd(
                "exec",
                "-T",
                "ai-service",
                "python",
                "-c",
                "from ai_service.settings import get_ai_settings; "
                "s=get_ai_settings(); print(s.agent_run_budget_seconds, "
                "s.rag_retrieval_timeout_seconds, s.ai_model_timeout_seconds, "
                "s.agent_understand_timeout_seconds, "
                "s.agent_understand_routing_enabled)",
            )
        ).stdout.strip(),
        "switch_env": env_value(SWITCH_KEY),
        "db": psql_json(
            "SELECT COALESCE(json_agg(row_to_json(q)), '[]'::json) FROM ("
            "SELECT now() AS db_now, current_setting('TimeZone') AS session_tz"
            ") q;"
        ),
        "conversation_ref_kinds": psql_json(
            "SELECT COALESCE(json_agg(row_to_json(q)), '[]'::json) FROM ("
            "SELECT channel, "
            "CASE WHEN external_ref LIKE 'eval:%' THEN 'eval' ELSE 'other' END "
            "AS ref_kind, count(*) AS count FROM conversations "
            "GROUP BY 1,2 ORDER BY 3 DESC) q;"
        ),
    }
    return info, token


def load_cases(limit):
    cases = []
    with GOLD_FILE.open(encoding="utf-8") as handle:
        for line in handle:
            text = line.strip()
            if not text:
                continue
            item = json.loads(text)
            messages = item.get("messages") or []
            if not messages:
                continue
            cases.append({"case_id": item["id"], "question": messages[0]})
    if limit and limit > 0:
        cases = cases[:limit]
    return cases


def eval_case(case, label, stamp, token):
    session_id = "verify-%s-%s-%s" % (label, stamp, case["case_id"])
    session_id = session_id[:64]
    http_json(
        "POST",
        "/internal/v1/eval/sessions",
        {"eval_session_id": session_id},
        token,
    )
    started = time.time()
    response = http_json(
        "POST",
        "/internal/v1/eval/messages",
        {
            "eval_session_id": session_id,
            "question": case["question"],
            "client_message_id": session_id,
        },
        token,
    )
    turn_id = response.get("turn_id")
    deadline = time.time() + POLL_TIMEOUT
    while time.time() < deadline:
        snapshot = http_json(
            "GET", "/internal/v1/eval/sessions/" + session_id, token=token
        )
        turns = snapshot.get("turns") or []
        turn = next(
            (item for item in turns if item.get("turn_id") == turn_id), None
        )
        if turn and turn.get("status") in EVAL_TERMINAL:
            runs = turn.get("runs") or []
            run = runs[-1] if runs else {}
            return {
                "case_id": case["case_id"],
                "eval_session_id": session_id,
                "turn_id": turn_id,
                "run_id": run.get("run_id"),
                "status": turn.get("status"),
                "outcome_type": run.get("outcome_type"),
                "last_error": run.get("last_error"),
                "latency_seconds": round(time.time() - started, 3),
            }
        time.sleep(POLL_INTERVAL)
    return {
        "case_id": case["case_id"],
        "eval_session_id": session_id,
        "turn_id": turn_id,
        "status": "TIMEOUT",
        "outcome_type": None,
        "latency_seconds": round(time.time() - started, 3),
    }


def db_enrich(run_ids):
    if not run_ids:
        return {}
    quoted = ",".join("'%s'" % run_id.replace("'", "''") for run_id in run_ids)
    sql = (
        "SELECT COALESCE(json_agg(row_to_json(q)), '[]'::json) FROM ("
        "SELECT r.id AS run_id, r.outcome_type, r.handoff_reason, "
        "r.diagnostics->>'error_code' AS error_code, "
        "m.content AS answer, "
        "(SELECT json_agg(ac.text ORDER BY ac.position) FROM answer_claims ac "
        "WHERE ac.run_id = r.id) AS claim_texts, "
        "(SELECT json_agg(ac.kind ORDER BY ac.position) FROM answer_claims ac "
        "WHERE ac.run_id = r.id) AS claim_kinds, "
        "(SELECT json_agg(c.source_id ORDER BY c.rank) FROM citations c "
        "WHERE c.run_id = r.id) AS citation_source_ids, "
        "(SELECT json_agg(c.evidence_kind ORDER BY c.rank) FROM citations c "
        "WHERE c.run_id = r.id) AS citation_evidence_kinds, "
        "(SELECT COALESCE(json_agg(json_build_object("
        "'claim', ac.kind, 'evidence', c.evidence_kind) "
        "ORDER BY ac.position, c.rank), '[]'::json) "
        "FROM answer_claims ac "
        "LEFT JOIN claim_citations cc ON cc.answer_claim_id = ac.id "
        "LEFT JOIN citations c ON c.id = cc.citation_id "
        "WHERE ac.run_id = r.id) AS claim_evidence "
        "FROM runs r LEFT JOIN messages m ON m.id = r.answer_message_id "
        "WHERE r.id IN (%s)) q;" % quoted
    )
    rows = psql_json(sql)
    return {row["run_id"]: row for row in rows}


def run_eval(label, limit, parallel):
    token = env_value("INTERNAL_SERVICE_TOKEN")
    stamp = datetime.datetime.utcnow().strftime("%Y%m%d%H%M%S")
    cases = load_cases(limit)
    results = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=parallel) as pool:
        futures = {
            pool.submit(eval_case, case, label, stamp, token): case
            for case in cases
        }
        for future in concurrent.futures.as_completed(futures):
            case = futures[future]
            try:
                results.append(future.result())
            except Exception as exc:  # noqa: BLE001
                results.append(
                    {
                        "case_id": case["case_id"],
                        "status": "ERROR",
                        "outcome_type": None,
                        "error": str(exc)[:300],
                    }
                )
    results.sort(key=lambda item: item["case_id"])
    enriched = db_enrich(
        [item["run_id"] for item in results if item.get("run_id")]
    )
    for item in results:
        item.update(enriched.get(item.get("run_id"), {}))
    report = {
        "label": label,
        "started_at": datetime.datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S"),
        "total": len(results),
        "cases": results,
        "summary": {
            "status": _counts(results, "status"),
            "outcome_type": _counts(results, "outcome_type"),
            "answer": sum(1 for item in results if item.get("answer")),
            "claims": sum(len(item.get("claim_texts") or []) for item in results),
            "citations": sum(
                len(item.get("citation_source_ids") or []) for item in results
            ),
        },
    }
    REPORT_DIR.mkdir(exist_ok=True)
    path = REPORT_DIR / ("deployment_verify_%s_%s.json" % (label, stamp))
    path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    report["report_path"] = str(path)
    return report


def _counts(items, key):
    counts = {}
    for item in items:
        value = item.get(key)
        value = value if value is not None else "NULL"
        counts[value] = counts.get(value, 0) + 1
    return counts


def _is_existence_violation(item):
    for pair in item.get("claim_evidence") or []:
        if pair.get("claim") != "EXISTENCE":
            continue
        if pair.get("evidence") not in EXISTENCE_EVIDENCE:
            return True
    return False


def compare_reports(off_report, on_report):
    off = {item["case_id"]: item for item in off_report["cases"]}
    on = {item["case_id"]: item for item in on_report["cases"]}
    common = sorted(set(off) & set(on))
    diffs = []
    same_outcome = 0
    same_answer = 0
    same_claims = 0
    same_citations = 0
    violations = []
    invalid = []
    for case_id in common:
        left = off[case_id]
        right = on[case_id]
        if left.get("status") in ("TIMEOUT", "ERROR") or right.get("status") in (
            "TIMEOUT",
            "ERROR",
        ):
            invalid.append(case_id)
            continue
        changed = []
        if left.get("outcome_type") != right.get("outcome_type"):
            changed.append("outcome_type")
        if left.get("answer") != right.get("answer"):
            changed.append("answer")
        if (left.get("claim_texts") or []) != (right.get("claim_texts") or []):
            changed.append("claim_texts")
        if (left.get("citation_source_ids") or []) != (
            right.get("citation_source_ids") or []
        ):
            changed.append("citation_source_ids")
        if not changed:
            same_outcome += 1
            same_answer += 1
            same_claims += 1
            same_citations += 1
            continue
        if "outcome_type" not in changed:
            same_outcome += 1
        if "answer" not in changed:
            same_answer += 1
        if "claim_texts" not in changed:
            same_claims += 1
        if "citation_source_ids" not in changed:
            same_citations += 1
        diffs.append({"case_id": case_id, "changed": changed})
        if _is_existence_violation(left) or _is_existence_violation(right):
            violations.append(case_id)
    return {
        "total": len(common),
        "valid_total": len(common) - len(invalid),
        "invalid_cases": invalid,
        "same_outcome": same_outcome,
        "same_answer": same_answer,
        "same_claims": same_claims,
        "same_citations": same_citations,
        "diff_count": len(diffs),
        "diffs": diffs,
        "existence_violations": violations,
    }


def set_switch(value, yes):
    old = env_value(SWITCH_KEY)
    if old.lower() == value.lower():
        return old
    if not yes:
        _fail("修改 %s 需要显式 --yes" % SWITCH_KEY)
    lines = ENV_FILE.read_text(encoding="utf-8").splitlines()
    found = False
    for index, line in enumerate(lines):
        if line.startswith(SWITCH_KEY + "="):
            lines[index] = "%s=%s" % (SWITCH_KEY, value)
            found = True
    if not found:
        lines.append("%s=%s" % (SWITCH_KEY, value))
    ENV_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("switch %s: %s -> %s，重启 app/ai-service" % (SWITCH_KEY, old, value))
    run_cmd(compose_cmd("up", "-d", "app", "ai-service"))
    wait_health()
    wait_ai_health()
    actual = run_cmd(
        compose_cmd(
            "exec",
            "-T",
            "ai-service",
            "python",
            "-c",
            "from ai_service.settings import get_ai_settings; "
            "print(get_ai_settings().agent_understand_routing_enabled)",
        )
    ).stdout.strip()
    if actual.lower() != value.lower():
        _fail("开关未生效：期望 %s，实际 %s" % (value, actual))
    return old


def run_t2():
    token = env_value("INTERNAL_SERVICE_TOKEN")
    stamp = datetime.datetime.utcnow().strftime("%Y%m%d%H%M%S")
    case = {"case_id": "handoff-%s" % stamp, "question": "请帮我转人工"}
    result = eval_case(case, "handoff", stamp, token)
    outbox = []
    if result.get("run_id"):
        outbox = psql_json(
            "SELECT COALESCE(json_agg(row_to_json(q)), '[]'::json) FROM ("
            "SELECT r.id, r.outcome_type, r.handoff_reason, "
            "o.id AS outbox_id, o.status, o.attempts, o.last_error "
            "FROM runs r LEFT JOIN handoff_outbox o ON o.run_id = r.id "
            "WHERE r.id = '%s') q;" % result["run_id"].replace("'", "''")
        )
    return {"eval": result, "outbox": outbox}


def run_t3(deploy_time):
    if not deploy_time:
        deploy_time = app_started_at()
    if not _DEPLOY_TIME_RE.match(deploy_time):
        _fail("部署时间格式应为 YYYY-MM-DD HH:MM:SS（UTC）")
    sql = (
        "SELECT COALESCE(json_agg(row_to_json(q)), '[]'::json) FROM ("
        "SELECT r.status, COALESCE(r.outcome_type,'NULL') AS outcome, "
        "COALESCE(r.diagnostics->>'error_code','UNKNOWN') AS code, "
        "count(*) AS count FROM runs r "
        "JOIN turns t ON t.id = r.turn_id "
        "JOIN conversations c ON c.id = t.conversation_id "
        "WHERE r.created_at >= TIMESTAMP '%s' "
        "AND COALESCE(c.external_ref,'') NOT LIKE 'eval:%%' "
        "GROUP BY 1,2,3 ORDER BY 1,2,3) q;" % deploy_time
    )
    rows = psql_json(sql)
    denominator = 0
    unknown = 0
    new_codes = {}
    for row in rows:
        count = int(row.get("count") or 0)
        code = row.get("code") or "UNKNOWN"
        if row.get("status") in FAILURE_STATUSES or row.get("outcome") == "DEGRADED":
            denominator += count
            if code == "UNKNOWN":
                unknown += count
        if code in ("LEASE_EXPIRED", "LEASE_EXPIRED_RETRYING", "RUN_CANCELLED"):
            new_codes[code] = new_codes.get(code, 0) + count
    return {
        "deploy_time": deploy_time,
        "rows": rows,
        "failure_denominator": denominator,
        "unknown": unknown,
        "unknown_ratio": (round(float(unknown) / denominator, 4) if denominator else None),
        "new_codes": new_codes,
        "sample_note": (
            "样本不足 20，只报计数，不外推占比" if denominator < 20 else "可报占比"
        ),
    }


def summarize_metrics(text):
    buckets = {}
    counts = {}
    sums = {}
    tokens = {}
    for line in text.splitlines():
        match = _METRIC_RE.match(line.strip())
        if not match:
            continue
        name = match.group("name")
        labels = match.group("labels") or ""
        value = float(match.group("value"))
        if name.endswith("_bucket"):
            le_match = _LE_RE.search(labels)
            if not le_match:
                continue
            family = name[: -len("_bucket")]
            bucket_map = buckets.setdefault(family, {})
            bucket_map[le_match.group(1)] = bucket_map.get(le_match.group(1), 0.0) + value
        elif name.endswith("_count"):
            family = name[: -len("_count")]
            counts[family] = counts.get(family, 0.0) + value
        elif name.endswith("_sum"):
            family = name[: -len("_sum")]
            sums[family] = sums.get(family, 0.0) + value
        elif name.endswith("_tokens_total"):
            family = name[: -len("_total")]
            direction = _label_value(labels, "direction") or "unknown"
            tokens.setdefault(family, {})[direction] = (
                tokens.setdefault(family, {}).get(direction, 0.0) + value
            )
    histograms = {}
    for family, bucket_map in buckets.items():
        total = counts.get(family, bucket_map.get("+Inf", 0.0))
        target = 0.95 * total
        cumulative = 0.0
        p95 = None
        for bound, count in sorted(
            ((key, val) for key, val in bucket_map.items() if key != "+Inf"),
            key=lambda pair: float(pair[0]),
        ):
            cumulative += count
            if cumulative >= target:
                p95 = float(bound)
                break
        histograms[family] = {
            "count": total,
            "p95_bucket_upper": p95,
            "buckets": bucket_map,
        }
    routing_buckets = {}
    routing_count = 0.0
    for family, bucket_map in buckets.items():
        if not family.startswith("understanding_routing_"):
            continue
        routing_count += counts.get(family, bucket_map.get("+Inf", 0.0))
        for bound, count in bucket_map.items():
            routing_buckets[bound] = routing_buckets.get(bound, 0.0) + count
    if routing_buckets:
        target = 0.95 * routing_count
        cumulative = 0.0
        p95 = None
        for bound, count in sorted(
            ((key, val) for key, val in routing_buckets.items() if key != "+Inf"),
            key=lambda pair: float(pair[0]),
        ):
            cumulative += count
            if cumulative >= target:
                p95 = float(bound)
                break
        histograms["understanding_routing_all_seconds"] = {
            "count": routing_count,
            "p95_bucket_upper": p95,
            "buckets": routing_buckets,
        }
    return {
        "histograms": histograms,
        "tokens": tokens,
        "bucket_config": list(HISTOGRAM_BUCKETS),
        "notes": [
            "P95 是桶上界，不是插值精确值",
            "histogram 为进程内累计，重启清零",
            "RAG 与整轮 P95 当前无 histogram，未验证",
        ],
    }


def _label_value(labels, key):
    match = re.search(r'%s="([^"]*)"' % re.escape(key), labels)
    return match.group(1) if match else None


def run_t4():
    token = env_value("INTERNAL_SERVICE_TOKEN")
    wait_ai_health(retries=15)
    return summarize_metrics(fetch_metrics(token))


def safe_run(label, func):
    """单步失败只记录，不中断整轮；报告里保留错误原因。"""
    try:
        return func()
    except Exception as exc:  # noqa: BLE001
        print("%s 失败：%s" % (label, exc))
        return {"error": str(exc)}


def build_gate(preflight_info, t1_compare, t2_result, t3_result, t4_result, t5_result):
    blockers = []
    for label, result in (("T2", t2_result), ("T3", t3_result), ("T4", t4_result)):
        if result and result.get("error"):
            blockers.append("%s 失败：%s" % (label, result["error"]))
    if t1_compare is None:
        blockers.append("T1 未完成 off/on 比对")
    elif t1_compare.get("invalid_cases"):
        blockers.append(
            "T1 有超时/错误用例，比对无效：%s" % t1_compare["invalid_cases"]
        )
    elif t1_compare.get("existence_violations"):
        blockers.append("T1 存在性违规：%s" % t1_compare["existence_violations"])
    elif t1_compare.get("diff_count"):
        blockers.append("T1 有 %d 条字段差异，需人工判定是否可解释" % t1_compare["diff_count"])
    if not t2_result or not t2_result.get("eval"):
        blockers.append("T2 未触发 handoff")
    elif t2_result["eval"].get("outcome_type") != "HANDOFF":
        blockers.append("T2 outcome 不是 HANDOFF")
    else:
        outbox = t2_result.get("outbox") or []
        if not outbox or not outbox[0].get("outbox_id"):
            blockers.append("T2 无 outbox 记录（handoff_enabled=false 或未落库）")
    if t3_result.get("failure_denominator", 0) < 20:
        blockers.append("T3 生产样本不足 20，不能给占比结论")
    if t4_result.get("histograms", {}).get("model_call_seconds", {}).get("count", 0) == 0:
        blockers.append("T4 模型 histogram 无样本")
    if not t5_result or not t5_result.get("restored"):
        blockers.append("T5 回滚未执行或未确认恢复")
    return {
        "s1_ready": not blockers,
        "blockers": blockers,
        "notes": [
            "飞书机器人投递按甲方口径未测",
            "RAG/整轮 P95 未验证",
            "评测会话均以 eval:verify-* 前缀隔离，T3 已排除",
        ],
    }


def write_summary(summary):
    REPORT_DIR.mkdir(exist_ok=True)
    path = REPORT_DIR / "deployment_verify_summary.json"
    path.write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return str(path)


def latest_report(label):
    files = sorted(REPORT_DIR.glob("deployment_verify_%s_*.json" % label))
    if not files:
        _fail("找不到 %s 报告，请先跑 all 或 eval --label %s" % (label, label))
    return json.loads(files[-1].read_text(encoding="utf-8"))


def run_post(args):
    """复用已有 off/on 报告，补跑 T4/T2/T3 与门禁；不再切换开关。"""
    if not args.eval_ok:
        _fail("post 会创建 handoff 评测会话，必须显式 --eval-ok")
    off_report = latest_report("off")
    on_report = latest_report("on")
    compare = compare_reports(off_report, on_report)
    t5_result = {
        "restored": env_value(SWITCH_KEY).lower() == "false",
        "source": "previous all run",
    }
    t4_result = safe_run("t4", run_t4)
    t2_result = safe_run("t2", run_t2)
    deploy_time = args.deploy_time or app_started_at()
    t3_result = safe_run("t3", lambda: run_t3(deploy_time))
    gate = build_gate({}, compare, t2_result, t3_result, t4_result, t5_result)
    summary = {
        "generated_at": datetime.datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S"),
        "preflight": {"mode": "post", "deploy_time": deploy_time},
        "t1": {
            "off": off_report.get("summary"),
            "on": on_report.get("summary"),
            "compare": compare,
        },
        "t2": t2_result,
        "t3": t3_result,
        "t4": t4_result,
        "t5": t5_result,
        "gate": gate,
    }
    path = write_summary(summary)
    print("summary:", path)
    print("S1 ready:", gate["s1_ready"])
    for blocker in gate["blockers"]:
        print(" -", blocker)


def run_all(args):
    if not args.eval_ok:
        _fail("all 会创建评测会话，必须显式 --eval-ok")
    info, _token = preflight()
    deploy_time = args.deploy_time or app_started_at()
    current = env_value(SWITCH_KEY)
    if current.lower() == "true":
        if args.apply_config and args.yes:
            set_switch("false", True)
        else:
            _fail("当前开关为 true；请先授权关闭或手动关闭后再跑基线")
    off_report = run_eval("off", args.limit, args.parallel)
    on_report = None
    compare = None
    t5_result = None
    if args.apply_config and args.yes:
        set_switch("true", True)
        try:
            on_report = run_eval("on", args.limit, args.parallel)
            compare = compare_reports(off_report, on_report)
        finally:
            set_switch("false", True)
            t5_result = {
                "restored": env_value(SWITCH_KEY).lower() == "false",
                "restored_at": datetime.datetime.utcnow().strftime(
                    "%Y-%m-%d %H:%M:%S"
                ),
            }
    else:
        print("未加 --apply-config --yes：跳过 T1 ON 与 T5 回滚")
    t4_result = safe_run("t4", run_t4)
    t2_result = safe_run("t2", run_t2)
    t3_result = safe_run("t3", lambda: run_t3(deploy_time))
    gate = build_gate(info, compare, t2_result, t3_result, t4_result, t5_result)
    summary = {
        "generated_at": datetime.datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S"),
        "preflight": info,
        "t1": {
            "off": off_report.get("summary"),
            "on": on_report.get("summary") if on_report else None,
            "compare": compare,
        },
        "t2": t2_result,
        "t3": t3_result,
        "t4": t4_result,
        "t5": t5_result,
        "gate": gate,
    }
    path = write_summary(summary)
    print("summary:", path)
    print("S1 ready:", gate["s1_ready"])
    for blocker in gate["blockers"]:
        print(" -", blocker)


def self_test():
    text = (
        '# TYPE model_call_seconds histogram\n'
        'model_call_seconds_bucket{le="1",model="m"} 3\n'
        'model_call_seconds_bucket{le="3",model="m"} 5\n'
        'model_call_seconds_bucket{le="+Inf",model="m"} 5\n'
        'model_call_seconds_count{model="m"} 5\n'
        'model_call_seconds_sum{model="m"} 4.6\n'
        'model_tokens_total{direction="input",model="m"} 11\n'
    )
    metrics = summarize_metrics(text)
    assert metrics["histograms"]["model_call_seconds"]["p95_bucket_upper"] == 3.0
    off = {
        "cases": [
            {
                "case_id": "G001",
                "outcome_type": "ANSWER",
                "answer": "a",
                "claim_texts": ["c"],
                "citation_source_ids": ["s"],
                "claim_evidence": [
                    {"claim": "EXISTENCE", "evidence": "CATALOG_RECORD"}
                ],
            }
        ]
    }
    on = {
        "cases": [
            {
                "case_id": "G001",
                "outcome_type": "ANSWER",
                "answer": "a",
                "claim_texts": ["c"],
                "citation_source_ids": ["s"],
                "claim_evidence": [
                    {"claim": "EXISTENCE", "evidence": "CATALOG_RECORD"}
                ],
            }
        ]
    }
    compare = compare_reports(off, on)
    assert compare["diff_count"] == 0
    assert compare["existence_violations"] == []
    print("self-test ok")


def main():
    parser = argparse.ArgumentParser(description="部署环境验证（默认只读）")
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("preflight")
    eval_parser = sub.add_parser("eval")
    eval_parser.add_argument("--label", required=True, choices=("off", "on"))
    eval_parser.add_argument("--limit", type=int, default=10)
    eval_parser.add_argument("--parallel", type=int, default=5)
    eval_parser.add_argument("--eval-ok", action="store_true")
    compare_parser = sub.add_parser("compare")
    compare_parser.add_argument("--off", required=True)
    compare_parser.add_argument("--on", required=True)
    t2_parser = sub.add_parser("t2")
    t2_parser.add_argument("--eval-ok", action="store_true")
    t3_parser = sub.add_parser("t3")
    t3_parser.add_argument("--deploy-time")
    sub.add_parser("t4")
    post_parser = sub.add_parser("post")
    post_parser.add_argument("--eval-ok", action="store_true")
    post_parser.add_argument("--deploy-time")
    switch_parser = sub.add_parser("switch")
    switch_parser.add_argument("--on", action="store_true")
    switch_parser.add_argument("--off", action="store_true")
    switch_parser.add_argument("--yes", action="store_true")
    all_parser = sub.add_parser("all")
    all_parser.add_argument("--limit", type=int, default=10)
    all_parser.add_argument("--parallel", type=int, default=5)
    all_parser.add_argument("--apply-config", action="store_true")
    all_parser.add_argument("--yes", action="store_true")
    all_parser.add_argument("--eval-ok", action="store_true")
    all_parser.add_argument("--deploy-time")
    sub.add_parser("self-test")
    args = parser.parse_args()

    if args.command == "preflight":
        info, _ = preflight()
        print(json.dumps(info, ensure_ascii=False, indent=2))
    elif args.command == "eval":
        if not args.eval_ok:
            _fail("eval 会创建评测会话，必须显式 --eval-ok")
        print(
            json.dumps(
                run_eval(args.label, args.limit, args.parallel),
                ensure_ascii=False,
                indent=2,
            )
        )
    elif args.command == "compare":
        off = json.loads(Path(args.off).read_text(encoding="utf-8"))
        on = json.loads(Path(args.on).read_text(encoding="utf-8"))
        print(json.dumps(compare_reports(off, on), ensure_ascii=False, indent=2))
    elif args.command == "t2":
        if not args.eval_ok:
            _fail("t2 会创建评测会话，必须显式 --eval-ok")
        print(json.dumps(run_t2(), ensure_ascii=False, indent=2))
    elif args.command == "t3":
        print(json.dumps(run_t3(args.deploy_time), ensure_ascii=False, indent=2))
    elif args.command == "t4":
        print(json.dumps(run_t4(), ensure_ascii=False, indent=2))
    elif args.command == "post":
        run_post(args)
    elif args.command == "switch":
        if not args.on and not args.off:
            _fail("switch 需要 --on 或 --off")
        old = set_switch("true" if args.on else "false", args.yes)
        print("old=%s new=%s" % (old, "true" if args.on else "false"))
    elif args.command == "all":
        run_all(args)
    elif args.command == "self-test":
        self_test()
    else:
        parser.print_help()
        sys.exit(1)


if __name__ == "__main__":
    main()
