r"""一条命令生成全链路部署包（tar.gz）。

在当前项目根目录运行：

```powershell
.\.venv\Scripts\python.exe deploy\build_package.py
```

可选：
    --kb-root D:\pyproject\knowledge_base
    --version 0.2.3
    --output dist

产物：dist/feature-assistant-full-<version>.tar.gz
内容：assistant 源码与 Dockerfile、knowledge_base 特征检索最小源码、
      deploy compose/env/脚本、datasets 验收问题；不含 .env、.venv、模型与数据。

打包只复制文件并计算 SHA256，不构建镜像、不连接 Milvus、不部署。
"""

from __future__ import annotations

import argparse
import hashlib
import shutil
import tarfile
import tempfile
from pathlib import Path

ASSISTANT_DIRS = ("feature_assistant", "ai_service", "migrations", "docker")
ASSISTANT_FILES = (
    "Dockerfile",
    "requirements.txt",
    "requirements.lock",
    "alembic.ini",
    "README.md",
)
KB_PACKAGE_FILES = (
    "__init__.py",
    "config/__init__.py",
    "config/config.py",
    "feature_knowledge/__init__.py",
    "feature_knowledge/api.py",
    "feature_knowledge/retrieval.py",
    "feature_knowledge/schemas.py",
    "feature_knowledge/storage.py",
    "feature_knowledge/converters.py",
    "feature_knowledge/import_data.py",
    "tool/__init__.py",
    "tool/logger.py",
    "tool/milvus_client.py",
    "tool/get_bge_embeddings.py",
    "tool/json_format.py",
)
EXCLUDE_PARTS = {"__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", "logs"}
EXCLUDE_SUFFIXES = {".pyc", ".pyo", ".log"}


def _should_include(path: Path) -> bool:
    return not (EXCLUDE_PARTS & set(path.parts)) and path.suffix not in EXCLUDE_SUFFIXES


def _copy_tree(source: Path, target: Path) -> int:
    count = 0
    for path in source.rglob("*"):
        if not path.is_file() or not _should_include(path):
            continue
        destination = target / path.relative_to(source)
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(path.read_bytes())
        count += 1
    return count


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def resolve_kb_root(cli_value: str | None) -> Path:
    """解析检索源码根目录：优先仓库内 vendored kb_src，其次 --kb-root。

    Args:
        cli_value: 命令行传入的 knowledge_base 根目录；None 表示未指定。

    Returns:
        包含 ``com/shizhuang/kb`` 的目录，可直接作为复制源。

    Raises:
        SystemExit: 显式路径不存在，或仓库内 kb_src 缺失且未提供 --kb-root。
    """
    if cli_value:
        root = Path(cli_value).expanduser().resolve()
        if not (root / "com" / "shizhuang" / "kb").is_dir():
            raise SystemExit(f"knowledge_base 不存在或结构不对：{root}")
        return root
    vendored = Path(__file__).resolve().parent / "knowledge_base" / "kb_src"
    if (vendored / "com" / "shizhuang" / "kb").is_dir():
        return vendored.resolve()
    raise SystemExit(
        "未找到仓库内 vendored kb_src："
        f"{vendored}；可用 --kb-root 指定外部 knowledge_base"
    )


def build() -> Path:
    parser = argparse.ArgumentParser(description="生成全链路部署 tar.gz")
    parser.add_argument(
        "--kb-root",
        default=None,
        help="knowledge_base 仓库根目录；缺省使用仓库内 deploy/knowledge_base/kb_src",
    )
    parser.add_argument(
        "--version", default=None, help="包版本，默认读 feature_assistant.__version__"
    )
    parser.add_argument("--output", default="dist", help="输出目录，默认 dist")
    args = parser.parse_args()

    project_root = Path(__file__).resolve().parents[1]
    kb_root = resolve_kb_root(args.kb_root)
    version = args.version
    if not version:
        namespace: dict[str, str] = {}
        exec(  # noqa: S102 - 只读取版本常量，避免导入应用依赖
            (project_root / "feature_assistant" / "__init__.py").read_text(encoding="utf-8"),
            namespace,
        )
        version = namespace.get("__version__", "local")
    output_dir = Path(args.output)
    if not output_dir.is_absolute():
        output_dir = project_root / output_dir
    output_dir.mkdir(parents=True, exist_ok=True)

    stage = Path(tempfile.mkdtemp(prefix=f".build-{version}-", dir=output_dir))
    archive = output_dir / f"feature-assistant-full-{version}.tar.gz"

    try:
        file_count = 0
        assistant_target = stage / "assistant"
        assistant_target.mkdir()
        for dirname in ASSISTANT_DIRS:
            source = project_root / dirname
            if not source.is_dir():
                raise SystemExit(f"缺少 assistant 目录：{source}")
            file_count += _copy_tree(source, assistant_target / dirname)
        for filename in ASSISTANT_FILES:
            source = project_root / filename
            if not source.is_file():
                raise SystemExit(f"缺少 assistant 文件：{source}")
            (assistant_target / filename).write_bytes(source.read_bytes())
            file_count += 1

        kb_target = stage / "knowledge_base"
        kb_package = kb_target / "kb_src" / "com" / "shizhuang" / "kb"
        for relative in KB_PACKAGE_FILES:
            source = kb_root / "com" / "shizhuang" / "kb" / relative
            if not source.is_file():
                raise SystemExit(f"knowledge_base 必需文件缺失：{source}")
            destination = kb_package / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(source.read_bytes())
            file_count += 1
        # com 与 com/shizhuang 的 __init__.py 不在 kb 包目录内。
        for relative in ("com/__init__.py", "com/shizhuang/__init__.py"):
            source = kb_root / relative
            if not source.is_file():
                raise SystemExit(f"knowledge_base 必需文件缺失：{source}")
            destination = kb_target / "kb_src" / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(source.read_bytes())
            file_count += 1

        deploy_source = project_root / "deploy"
        for filename in (
            "docker-compose.full.yml",
            ".env.full.example",
            "start.sh",
            "verify.sh",
            "env_sync.sh",
            "knowledge_base/Dockerfile",
            "knowledge_base/requirements.txt",
            "knowledge_base/feature_rag_main.py",
            "knowledge_base/start_rag_windows.py",
            "knowledge_base/rag_windows.env.example",
        ):
            source = deploy_source / filename
            if not source.is_file():
                raise SystemExit(f"deploy 必需文件缺失：{source}")
            destination = stage / "deploy" / filename
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(source.read_bytes())
            file_count += 1

        # compose 的 build context 是 ./knowledge_base，因此 Dockerfile 需位于该目录根部。
        (kb_target / "Dockerfile").write_bytes(
            (deploy_source / "knowledge_base" / "Dockerfile").read_bytes()
        )
        (kb_target / "requirements.txt").write_bytes(
            (deploy_source / "knowledge_base" / "requirements.txt").read_bytes()
        )
        (kb_target / "feature_rag_main.py").write_bytes(
            (deploy_source / "knowledge_base" / "feature_rag_main.py").read_bytes()
        )
        file_count += 3

        # 数据集只带验收问题与 manifest，不带原始/对抗 CSV（数据已在 Milvus）。
        datasets_target = stage / "datasets"
        for relative in (
            "manifest.json",
            "expected/smoke_questions.jsonl",
            "expected/retrieval_cases.jsonl",
            "expected/catalog_resolve_responses.json",
            "scripts/smoke_retrieval.py",
            "scripts/check_retrieval.py",
        ):
            source = project_root / "datasets" / relative
            if source.is_file():
                destination = datasets_target / relative
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_bytes(source.read_bytes())
                file_count += 1

        package_name = f"feature-assistant-full-{version}"
        with tarfile.open(archive, "w:gz") as tar:
            tar.add(stage, arcname=package_name)
        checksum = _sha256(archive)
        (archive.with_suffix(archive.suffix + ".sha256")).write_text(
            f"{checksum}  {archive.name}\n", encoding="ascii"
        )

        print(f"打包完成：{archive}")
        print(f"文件数：{file_count}；大小：{archive.stat().st_size / 1024 / 1024:.1f} MiB")
        print(f"SHA256：{checksum}")
        print(f"解压后执行：bash {package_name}/deploy/start.sh")
    finally:
        shutil.rmtree(stage, ignore_errors=True)
    return archive


if __name__ == "__main__":
    build()
