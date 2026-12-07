r"""批量导入特征口径 CSV 到 knowledge_base 的独立 Milvus 集合。

本脚本是 knowledge_base ``import_data table`` 的批量包装：
- 不自己生成向量、不直接连接 Milvus，复用现有 converter / embedding / 写入逻辑；
- 默认只做 ``--dry-run``，加 ``--apply`` 才正式写入；
- 默认导入 ``datasets/feature_csv``（正常证据层）；
- ``--kind adversarial`` 才导入 ``datasets/adversarial_csv``（状态冲突等评测构造）；
- 每个 CSV 独立调用一次 CLI，单个文件失败不会中断后续文件（可用 --stop-on-error）；
- 汇总 total/imported/skipped/failed/chunks，并保存每个文件的失败原因。

在本仓库根目录运行示例：

```powershell
# 1) 全部 dry-run（不加载模型、不写 Milvus）
.\.venv\Scripts\python.exe datasets\scripts\import_features.py `
  --collection kb_feature_chunks_evidence_20261205

# 2) 只试导一个文件
.\.venv\Scripts\python.exe datasets\scripts\import_features.py `
  --collection kb_feature_chunks_evidence_20261205 --only 14_user --apply

# 3) 正式批量导入
.\.venv\Scripts\python.exe datasets\scripts\import_features.py `
  --collection kb_feature_chunks_evidence_20261205 --apply

# 4) 对抗集合（必须显式指定，避免与正常证据混导）
.\.venv\Scripts\python.exe datasets\scripts\import_features.py `
  --kind adversarial --collection kb_feature_chunks_adversarial_20261205 --apply
```

退出码：0 全部成功；1 存在解析/导入失败；2 环境或参数错误。
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

MODULE = "com.shizhuang.kb.feature_knowledge.import_data"
DEFAULT_COLLECTION = ""  # 正式导入必须显式 --collection 或设置 FEATURE_CHUNKS_COLLECTION


def _default_kb_root() -> Path:
    """优先环境变量；否则按同级仓库推断 <pyproject>/knowledge_base。"""
    env_root = os.getenv("KNOWLEDGE_BASE_ROOT", "").strip()
    if env_root:
        return Path(env_root).expanduser().resolve()
    # scripts -> datasets -> 本仓库 -> pyproject
    workspace_parent = Path(__file__).resolve().parents[3]
    return workspace_parent / "knowledge_base"


def _default_python(kb_root: Path) -> Path:
    """返回 knowledge_base 虚拟环境的 Python；不存在时回退当前解释器。"""
    if os.name == "nt":
        candidate = kb_root / ".venv" / "Scripts" / "python.exe"
    else:
        candidate = kb_root / ".venv" / "bin" / "python"
    return candidate if candidate.exists() else Path(sys.executable)


def _parse_args() -> argparse.Namespace:
    script_path = Path(__file__).resolve()
    datasets_root = script_path.parents[1]
    parser = argparse.ArgumentParser(
        description="批量导入特征 CSV（默认 dry-run，--apply 才写入）"
    )
    parser.add_argument(
        "--kind",
        choices=("normal", "adversarial"),
        default="normal",
        help="normal=datasets/feature_csv；adversarial=datasets/adversarial_csv",
    )
    parser.add_argument(
        "--dataset-dir",
        default=None,
        help="显式指定 CSV 文件或目录；指定后忽略 --kind",
    )
    parser.add_argument(
        "--collection",
        default=os.getenv("FEATURE_CHUNKS_COLLECTION", DEFAULT_COLLECTION).strip(),
        help="目标 Milvus 集合；正式导入必填，也可用 FEATURE_CHUNKS_COLLECTION",
    )
    parser.add_argument(
        "--source-version",
        default=f"dataset-{datetime.now(UTC):%Y%m%d}",
        help="所有文件共用的 source_version，默认 dataset-<UTC日期>",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="真正调用 embedding 并写入 Milvus；不加则只 dry-run",
    )
    parser.add_argument(
        "--kb-root",
        default=str(_default_kb_root()),
        help="knowledge_base 仓库根目录",
    )
    parser.add_argument(
        "--kb-python",
        default=None,
        help="运行 knowledge_base 的 Python；默认使用 <kb-root>/.venv",
    )
    parser.add_argument("--only", default=None, help="只处理文件名包含该字符串的 CSV")
    parser.add_argument("--limit", type=int, default=None, help="最多处理 N 个文件")
    parser.add_argument(
        "--stop-on-error",
        action="store_true",
        help="某个文件失败后立即停止；默认继续处理后续文件",
    )
    parser.add_argument(
        "--timeout-seconds",
        type=float,
        default=1800,
        help="单个文件导入超时，默认 1800 秒（首次加载模型可能较慢）",
    )
    parser.add_argument(
        "--report",
        default=str(datasets_root / "last_import_report.json"),
        help="JSON 汇总报告路径",
    )
    return parser.parse_args()


def _resolve_files(args: argparse.Namespace, datasets_root: Path) -> list[Path]:
    if args.dataset_dir:
        target = Path(args.dataset_dir).expanduser()
        if not target.is_absolute():
            target = (Path.cwd() / target).resolve()
    else:
        subdir = "feature_csv" if args.kind == "normal" else "adversarial_csv"
        target = datasets_root / subdir

    if target.is_file():
        files = [target]
    elif target.is_dir():
        files = sorted(target.glob("*.csv"))
    else:
        raise FileNotFoundError(f"CSV 文件或目录不存在：{target}")

    if args.only:
        files = [path for path in files if args.only in path.name]
    if args.limit is not None:
        if args.limit <= 0:
            raise ValueError("--limit 必须是正整数")
        files = files[: args.limit]
    if not files:
        suffix = f" / only={args.only}" if args.only else ""
        raise FileNotFoundError(f"没有匹配的 CSV：{target}{suffix}")
    return files


def _extract_report(output: str) -> dict[str, Any] | None:
    """从 CLI 混合输出中提取最后的 ImportReport JSON。

    embedding/依赖库可能把日志写到 stdout，因此不能简单 json.loads 整个输出。
    """
    decoder = json.JSONDecoder()
    found: dict[str, Any] | None = None
    for index, char in enumerate(output):
        if char != "{":
            continue
        try:
            value, _ = decoder.raw_decode(output[index:])
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict) and {"total", "failed", "chunks"} <= value.keys():
            found = value
    return found


def _run_one(
    *,
    python: Path,
    kb_root: Path,
    csv_path: Path,
    collection: str,
    source_version: str,
    apply: bool,
    timeout_seconds: float,
) -> dict[str, Any]:
    """调用一次 knowledge_base CLI；返回归一化结果，不抛子进程业务异常。"""
    command = [
        str(python),
        "-m",
        MODULE,
        "table",
        str(csv_path),
        "--collection",
        collection,
        "--source-version",
        source_version,
    ]
    if not apply:
        command.append("--dry-run")

    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    # 即使不从 kb_root 启动，也保证能 import com.*；cwd 同时设置。
    existing_pythonpath = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = (
        str(kb_root) + (os.pathsep + existing_pythonpath if existing_pythonpath else "")
    )

    try:
        completed = subprocess.run(
            command,
            cwd=str(kb_root),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_seconds,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        return {
            "file": csv_path.name,
            "status": "ERROR",
            "error": f"TIMEOUT after {timeout_seconds}s",
            "stdout": (exc.stdout or "")[-2000:] if isinstance(exc.stdout, str) else "",
            "stderr": (exc.stderr or "")[-2000:] if isinstance(exc.stderr, str) else "",
        }
    except OSError as exc:
        return {"file": csv_path.name, "status": "ERROR", "error": f"{type(exc).__name__}: {exc}"}

    combined = "\n".join(part for part in (completed.stdout, completed.stderr) if part)
    report = _extract_report(combined)
    if report is None:
        return {
            "file": csv_path.name,
            "status": "ERROR",
            "returncode": completed.returncode,
            "error": "未解析到 ImportReport JSON",
            "output_tail": combined[-4000:],
        }

    failed = int(report.get("failed") or 0)
    ok = completed.returncode == 0 and failed == 0
    return {
        "file": csv_path.name,
        "status": "OK" if ok else "FAILED",
        "returncode": completed.returncode,
        **report,
    }


def main() -> int:
    args = _parse_args()
    datasets_root = Path(__file__).resolve().parents[1]
    kb_root = Path(args.kb_root).expanduser().resolve()
    python = (
        Path(args.kb_python).expanduser().resolve()
        if args.kb_python
        else _default_python(kb_root)
    )

    if not kb_root.is_dir():
        print(f"[配置错误] knowledge_base 目录不存在：{kb_root}", file=sys.stderr)
        return 2
    if not python.exists():
        print(f"[配置错误] Python 不存在：{python}", file=sys.stderr)
        return 2
    if args.apply and not args.collection:
        print(
            "[配置错误] 正式导入必须显式 --collection 或设置 FEATURE_CHUNKS_COLLECTION；"
            "请使用独立特征集合，不要写入通用知识集合。",
            file=sys.stderr,
        )
        return 2
    if not args.source_version.strip() or len(args.source_version) > 64:
        print("[配置错误] --source-version 长度必须为 1–64", file=sys.stderr)
        return 2

    try:
        files = _resolve_files(args, datasets_root)
    except (FileNotFoundError, ValueError) as exc:
        print(f"[配置错误] {exc}", file=sys.stderr)
        return 2

    print(f"模式：{'APPLY（写入 Milvus）' if args.apply else 'DRY-RUN（不写入）'}")
    print(f"集合：{args.collection or '(dry-run 未指定)'}")
    print(f"source_version：{args.source_version}")
    print(f"knowledge_base：{kb_root}")
    print(f"Python：{python}")
    print(f"待处理文件：{len(files)}")

    results: list[dict[str, Any]] = []
    for index, csv_path in enumerate(files, start=1):
        print(f"[{index}/{len(files)}] {csv_path.name} ...", flush=True)
        result = _run_one(
            python=python,
            kb_root=kb_root,
            csv_path=csv_path,
            collection=args.collection,
            source_version=args.source_version,
            apply=args.apply,
            timeout_seconds=args.timeout_seconds,
        )
        results.append(result)
        if result["status"] == "OK":
            print(
                "    OK "
                f"total={result.get('total')} imported={result.get('imported')} "
                f"skipped={result.get('skipped')} chunks={result.get('chunks')}"
            )
        else:
            print(f"    {result['status']}: {result.get('error') or '存在行级失败'}")
            for failure in (result.get("failures") or [])[:10]:
                print(f"      row={failure.get('row')} error={failure.get('error')}")
            if result.get("output_tail"):
                print(result["output_tail"])
            if args.stop_on_error:
                print("已按 --stop-on-error 停止后续文件。")
                break

    summary: dict[str, int] = {}
    for key in ("total", "imported", "skipped", "failed", "chunks"):
        summary[key] = sum(int(item.get(key) or 0) for item in results)
    summary["files_ok"] = sum(item["status"] == "OK" for item in results)
    summary["files_failed"] = sum(item["status"] != "OK" for item in results)
    summary["files_processed"] = len(results)

    report_path = Path(args.report).expanduser()
    if not report_path.is_absolute():
        report_path = (Path.cwd() / report_path).resolve()
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(
        json.dumps(
            {
                "generated_at": datetime.now(UTC).isoformat(),
                "mode": "apply" if args.apply else "dry_run",
                "collection": args.collection or None,
                "source_version": args.source_version,
                "kb_root": str(kb_root),
                "dataset_kind": args.kind,
                "summary": summary,
                "files": results,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    print("\n汇总：" + json.dumps(summary, ensure_ascii=False))
    print(f"报告：{report_path}")
    return 1 if summary["files_failed"] else 0


if __name__ == "__main__":
    sys.exit(main())
