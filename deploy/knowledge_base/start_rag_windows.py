"""Windows 本机启动 Feature RAG（GPU）。

用法（在项目根目录或任意目录均可）：

    python deploy/knowledge_base/start_rag_windows.py
    python deploy/knowledge_base/start_rag_windows.py --token <64位hex>
    python deploy/knowledge_base/start_rag_windows.py \
        --env-file deploy/knowledge_base/rag_windows.env

脚本会自动切换到 ``D:\\pyproject\\knowledge_base\\.venv\\Scripts\\python.exe``，
把 knowledge_base 加入 ``PYTHONPATH``，并设置 Windows 侧 RAG 环境变量，
不需要再手工执行一长串 PowerShell。

脚本优先使用本项目 ``.venv``；当前项目 ``.venv`` 缺少
FlagEmbedding/pymilvus/torch 时，会自动回退到 ``knowledge_base/.venv``。
也可用 ``--python`` 显式指定解释器。

Token 来源优先级：``--token`` > 进程环境变量 ``RAG_RETRIEVAL_TOKEN`` >
``--env-file`` / 默认 ``rag_windows.env`` 中的 ``RAG_RETRIEVAL_TOKEN``。

默认配置可通过 ``rag_windows.env``（参考同目录 ``rag_windows.env.example``）覆盖，
该文件包含密钥，已加入 ``.gitignore``，不要提交。
"""

from __future__ import annotations

import argparse
import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = SCRIPT_DIR.parent.parent
DEFAULT_KNOWLEDGE_ROOT = Path(r"D:\pyproject\knowledge_base")
DEFAULT_ENV_FILE = SCRIPT_DIR / "rag_windows.env"

DEFAULTS = {
    "FEATURE_CHUNKS_COLLECTION": "kb_feature_chunks_evidence_20261205",
    "KNOWLEDGE_ENV": "production",
    "RAG_MILVUS_URL": "http://192.168.91.100:19530",
    "RAG_BGE_M3_PATH": r"D:\ai_models\bge-m3",
    "RAG_BGE_DEVICE": "cuda",
    "RAG_BGE_FP16": "True",
    "LOG_LEVEL": "INFO",
}

TOKEN_KEY = "RAG_RETRIEVAL_TOKEN"


def _parse_env_file(path: Path) -> dict[str, str]:
    """解析简单 KEY=VALUE 文件；忽略注释并去掉外层引号。"""
    values: dict[str, str] = {}
    for raw in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].lstrip()
        key, separator, value = line.partition("=")
        if not separator:
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        values[key.strip()] = value
    return values


def _resolved_values(args: argparse.Namespace) -> tuple[dict[str, str], str]:
    """合并命令行、进程环境、env 文件与默认值，并返回 token 来源。"""
    env_file = Path(args.env_file).expanduser() if args.env_file else DEFAULT_ENV_FILE
    file_values: dict[str, str] = {}
    if env_file.is_file():
        file_values = _parse_env_file(env_file)
    elif args.env_file:
        raise SystemExit(f"env 文件不存在：{env_file}")

    values: dict[str, str] = {}
    for key, default in DEFAULTS.items():
        values[key] = os.environ.get(key) or file_values.get(key) or default

    if args.token:
        token = args.token
        token_source = "--token"
    elif os.environ.get(TOKEN_KEY):
        token = os.environ[TOKEN_KEY]
        token_source = "进程环境变量"
    elif file_values.get(TOKEN_KEY):
        token = file_values[TOKEN_KEY]
        token_source = str(env_file)
    else:
        token = ""
        token_source = ""
    token = token.strip()
    if not token:
        raise SystemExit(
            "缺少 RAG_RETRIEVAL_TOKEN。二选一：\n"
            "  1) 复制同目录 rag_windows.env.example 为 rag_windows.env，填入 64 位 hex；\n"
            "  2) 运行时加 --token <64位hex>。"
        )
    if not token.isascii():
        raise SystemExit(
            "RAG_RETRIEVAL_TOKEN 含非 ASCII 字符（中文/全角标点等），"
            "会导致 /retrieve 500。请使用纯 ASCII 的 64 位 hex。"
        )
    values[TOKEN_KEY] = token

    # feature_rag_main 兼容直接读取的变量；RAG_* 会在其后覆盖 knowledge_base/.env。
    values["MILVUS_URL"] = values["RAG_MILVUS_URL"]
    values["BGE_M3_PATH"] = values["RAG_BGE_M3_PATH"]
    values["BGE_DEVICE"] = values["RAG_BGE_DEVICE"]
    values["BGE_FP16"] = values["RAG_BGE_FP16"]
    return values, token_source


def _write_runtime_env(values: dict[str, str]) -> Path:
    """写临时 env 文件，确保 feature_rag_main 不会被项目根目录旧 .env 覆盖。"""
    path = Path(tempfile.gettempdir()) / "feature_rag_windows.env"
    lines = [f"{key}={value}" for key, value in values.items()]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


RAG_MODULES = ("uvicorn", "FlagEmbedding", "pymilvus", "torch")


def _current_has_rag_deps() -> bool:
    """当前解释器是否具备 RAG 运行依赖（不实际导入重模块）。"""
    return all(importlib.util.find_spec(name) is not None for name in RAG_MODULES)


def _python_has_rag_deps(python: Path) -> bool:
    """在目标解释器中检查依赖；只查 find_spec，不加载 torch/BGE。"""
    code = (
        "import importlib.util as u; "
        f"print(int(all(u.find_spec(m) for m in {RAG_MODULES!r})))"
    )
    try:
        result = subprocess.run(
            [str(python), "-c", code],
            capture_output=True,
            text=True,
            timeout=20,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0 and result.stdout.strip() == "1"


def _select_interpreter(args: argparse.Namespace, knowledge_root: Path) -> None:
    """优先使用本项目 .venv；缺依赖时再切到 knowledge_base/.venv。"""
    candidates: list[Path] = []
    if args.python:
        explicit = Path(args.python).expanduser()
        if not explicit.is_file():
            found = shutil.which(args.python)
            if found:
                explicit = Path(found)
        candidates.append(explicit)
    else:
        suffix = ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        candidates.extend(
            [
                Path(sys.executable),
                PROJECT_ROOT / ".venv" / suffix,
                knowledge_root / ".venv" / suffix,
            ]
        )

    seen: set[Path] = set()
    current = Path(sys.executable).resolve()
    for candidate in candidates:
        try:
            resolved = candidate.resolve()
        except OSError:
            continue
        if resolved in seen:
            continue
        seen.add(resolved)
        if not candidate.is_file():
            continue
        if resolved == current:
            if _current_has_rag_deps():
                print(f"[RAG启动器] 使用当前 Python：{candidate}")
                return
            continue
        if _python_has_rag_deps(candidate):
            print(f"[RAG启动器] 使用 Python：{candidate}")
            raise SystemExit(
                subprocess.call(
                    [str(candidate), str(Path(__file__).resolve()), *sys.argv[1:]]
                )
            )

    project_python = PROJECT_ROOT / ".venv" / (
        "Scripts/python.exe" if os.name == "nt" else "bin/python"
    )
    rag_python = knowledge_root / ".venv" / (
        "Scripts/python.exe" if os.name == "nt" else "bin/python"
    )
    raise SystemExit(
        "未找到包含 RAG 依赖的 Python（需要 "
        + "、".join(RAG_MODULES)
        + "）。\n"
        f"本项目 .venv：{project_python}\n"
        f"knowledge_base/.venv：{rag_python}\n"
        "本项目 .venv 当前缺少 FlagEmbedding/pymilvus/torch；RAG 依赖在 "
        "knowledge_base/.venv。\n"
        "如果坚持使用本项目 .venv，请把 RAG 依赖安装到该环境"
        "（参考 D:\\pyproject\\knowledge_base\\pyproject.toml，"
        "或在 knowledge_base 下执行 uv sync）。\n"
        "或运行时显式指定：--python <python.exe>"
    )


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Windows 本机启动 Feature RAG")
    parser.add_argument("--token", help="RAG_RETRIEVAL_TOKEN（64 位 hex，默认读 env 文件）")
    parser.add_argument("--env-file", help=f"env 文件，默认 {DEFAULT_ENV_FILE}")
    parser.add_argument(
        "--knowledge-root",
        default=os.environ.get("KNOWLEDGE_BASE_ROOT", str(DEFAULT_KNOWLEDGE_ROOT)),
        help="knowledge_base 仓库路径",
    )
    parser.add_argument("--host", default="0.0.0.0", help="监听地址，默认 0.0.0.0")
    parser.add_argument("--port", type=int, default=8009, help="监听端口，默认 8009")
    parser.add_argument("--log-level", default=None, help="uvicorn 日志级别，默认 INFO")
    parser.add_argument(
        "--python",
        help="指定 Python 解释器；默认优先本项目 .venv，缺少 RAG 依赖时回退 knowledge_base/.venv",
    )
    return parser


def main() -> int:
    args = _build_parser().parse_args()
    knowledge_root = Path(args.knowledge_root).expanduser()
    if not (knowledge_root / "com" / "shizhuang" / "kb").is_dir():
        raise SystemExit(f"knowledge_root 不存在或不是 knowledge_base：{knowledge_root}")
    if not (SCRIPT_DIR / "feature_rag_main.py").is_file():
        raise SystemExit(f"缺少 feature_rag_main.py：{SCRIPT_DIR}")

    _select_interpreter(args, knowledge_root)

    values, token_source = _resolved_values(args)
    runtime_env = _write_runtime_env(values)

    for key, value in values.items():
        os.environ[key] = value
    os.environ["RAG_ENV_FILE"] = str(runtime_env)
    os.environ["PYTHONPATH"] = os.pathsep.join(
        [str(knowledge_root), str(SCRIPT_DIR), os.environ.get("PYTHONPATH", "")]
    ).rstrip(os.pathsep)

    if str(knowledge_root) not in sys.path:
        sys.path.insert(0, str(knowledge_root))
    if str(SCRIPT_DIR) not in sys.path:
        sys.path.insert(0, str(SCRIPT_DIR))
    os.chdir(SCRIPT_DIR)

    token = values[TOKEN_KEY]
    token_ok = len(token) == 64 and all(ch in "0123456789abcdefABCDEF" for ch in token)
    if not token_ok:
        print(
            f"[RAG启动器] 警告：token 长度 {len(token)}，不是 64 位 hex；"
            "请确认与 Linux .env.production 完全一致"
        )
    bge_path = Path(values["RAG_BGE_M3_PATH"])
    if not bge_path.exists():
        print(f"[RAG启动器] 警告：BGE 模型目录不存在：{bge_path}")

    print(f"[RAG启动器] knowledge_root={knowledge_root}")
    print(
        f"[RAG启动器] token_len={len(token)} ascii={token.isascii()} "
        f"prefix={token[:4]} suffix={token[-4:]} source={token_source}"
    )
    print(
        "[RAG启动器] "
        f"milvus={values['RAG_MILVUS_URL']} collection={values['FEATURE_CHUNKS_COLLECTION']} "
        f"bge={values['RAG_BGE_M3_PATH']} device={values['RAG_BGE_DEVICE']} "
        f"fp16={values['RAG_BGE_FP16']}"
    )
    print(f"[RAG启动器] 监听 http://{args.host}:{args.port}，Ctrl+C 停止")

    import uvicorn

    log_level = (args.log_level or values.get("LOG_LEVEL") or "INFO").lower()
    uvicorn.run(
        "feature_rag_main:app",
        host=args.host,
        port=args.port,
        log_level=log_level,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
