r"""生成平铺版全链路部署 zip（解压后直接 bash deploy.sh）。

在项目根目录运行：

```powershell
.\.venv\Scripts\python.exe deploy\build_deploy_zip.py
```

默认读取仓库内 vendored 的最小子集 ``deploy/knowledge_base/kb_src``
（可用 ``--kb-root`` 指向外部 knowledge_base 兜底），输出：

```text
dist/feature-assistant-deploy-20261209.zip
dist/feature-assistant-deploy-20261209.zip.sha256
```

打包只复制源码/脚本/配置模板并计算 SHA256，不构建镜像、不连接 Milvus、不部署。
部署机不需要 knowledge_base 仓库，也不使用 .env.full / deploy/start.sh。
"""

from __future__ import annotations

import argparse
import hashlib
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path

DEPLOY_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = DEPLOY_DIR.parent
sys.path.insert(0, str(DEPLOY_DIR))

from build_package import KB_PACKAGE_FILES, resolve_kb_root  # noqa: E402

ASSISTANT_DIRS = ("feature_assistant", "ai_service", "migrations", "docker", "tests")
ROOT_FILES = (
    "Dockerfile",
    "requirements.txt",
    "requirements.lock",
    "requirements-dev.txt",
    "pyproject.toml",
    "sitecustomize.py",
    "alembic.ini",
    "docker-compose.yml",
    "docker-compose.rag.yml",
    "docker-compose.prometheus.yml",
    "deploy.sh",
    "verify.sh",
    ".env.production.example",
    ".dockerignore",
    ".github/workflows/ci.yml",
    ".github/workflows/eval-l1.yml",
)
DATASET_DIRS = (
    "feature_csv",
    "adversarial_csv",
    "raw",
    "sop",
    "gold",
    "intent",
    "l3",
)
DATASET_FILES = (
    "manifest.json",
    "expected/smoke_questions.jsonl",
    "expected/retrieval_cases.jsonl",
    "expected/catalog_resolve_responses.json",
    "scripts/smoke_retrieval.py",
    "scripts/check_retrieval.py",
    "scripts/import_features.py",
    "scripts/build_dataset.py",
    "scripts/aggregate_production_outcomes.py",
    "scripts/sample_production_turns.py",
    "scripts/run_eval_suite.py",
    "scripts/eval_understanding.py",
    "scripts/eval_existence_gate.py",
    "scripts/check_agent_replay.py",
)
RAG_DEPLOY_FILES = (
    "knowledge_base/Dockerfile",
    "knowledge_base/requirements.txt",
    "knowledge_base/feature_rag_main.py",
    "knowledge_base/start_rag_windows.py",
    "knowledge_base/rag_windows.env.example",
)
DEPLOY_FILES = (
    "build_package.py",
    "build_deploy_zip.py",
    "env_sync.sh",
    "prometheus/prometheus.yml",
)
EXCLUDE_PARTS = {
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    "logs",
}
EXCLUDE_SUFFIXES = {".pyc", ".pyo", ".log", ".tmp"}


def _is_real_env_file(path: Path) -> bool:
    """只允许显式复制 *.env.example，目录树中的实际 env 一律排除。"""
    name = path.name
    return not name.endswith(".example") and (
        name == ".env" or name.endswith(".env") or name.startswith(".env.")
    )


def _should_include(path: Path) -> bool:
    return (
        not (EXCLUDE_PARTS & set(path.parts))
        and path.suffix not in EXCLUDE_SUFFIXES
        and not _is_real_env_file(path)
    )


def _copy_file(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    if source.suffix == ".sh":
        text = source.read_text(encoding="utf-8").replace("\r\n", "\n")
        target.write_text(text, encoding="utf-8", newline="\n")
    else:
        target.write_bytes(source.read_bytes())


def _copy_tree(source: Path, target: Path) -> int:
    count = 0
    for path in source.rglob("*"):
        if not path.is_file() or not _should_include(path):
            continue
        _copy_file(path, target / path.relative_to(source))
        count += 1
    return count


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _version() -> str:
    namespace: dict[str, str] = {}
    exec(  # noqa: S102 - 只读取版本常量，避免导入应用依赖
        (PROJECT_ROOT / "feature_assistant" / "__init__.py").read_text(encoding="utf-8"),
        namespace,
    )
    return namespace.get("__version__", "local")


def _remove_stage(path: Path) -> None:
    """删除临时目录；Windows 上只读文件会让 rmtree 静默失败，先去掉只读位。"""
    for item in path.rglob("*"):
        try:
            item.chmod(0o700)
        except OSError:
            pass
    shutil.rmtree(path, ignore_errors=True)


def build() -> Path:
    parser = argparse.ArgumentParser(description="生成平铺版全链路部署 zip")
    parser.add_argument(
        "--kb-root",
        default=None,
        help="knowledge_base 仓库根目录；缺省使用仓库内 deploy/knowledge_base/kb_src",
    )
    parser.add_argument(
        "--version",
        default=None,
        help="包版本，默认读 feature_assistant.__version__",
    )
    parser.add_argument(
        "--name",
        default="feature-assistant-deploy-20261209",
        help="解压后的顶层目录名/zip 名（不含 .zip）",
    )
    parser.add_argument("--output", default="dist", help="输出目录，默认 dist")
    args = parser.parse_args()

    version = args.version or _version()
    package_name = args.name
    kb_root = resolve_kb_root(args.kb_root)
    output_dir = Path(args.output)
    if not output_dir.is_absolute():
        output_dir = PROJECT_ROOT / output_dir
    output_dir.mkdir(parents=True, exist_ok=True)

    stage = Path(tempfile.mkdtemp(prefix=f".build-deploy-{version}-", dir=output_dir))
    package_root = stage / package_name
    package_root.mkdir()
    try:
        file_count = 0

        for dirname in ASSISTANT_DIRS:
            source = PROJECT_ROOT / dirname
            if not source.is_dir():
                raise SystemExit(f"缺少 assistant 目录：{source}")
            file_count += _copy_tree(source, package_root / dirname)

        for filename in ROOT_FILES:
            source = PROJECT_ROOT / filename
            if not source.is_file():
                raise SystemExit(f"缺少必需文件：{source}")
            _copy_file(source, package_root / filename)
            file_count += 1

        kb_target = package_root / "knowledge_base"
        kb_package = kb_target / "kb_src" / "com" / "shizhuang" / "kb"
        for relative in KB_PACKAGE_FILES:
            source = kb_root / "com" / "shizhuang" / "kb" / relative
            if not source.is_file():
                raise SystemExit(f"knowledge_base 必需文件缺失：{source}")
            _copy_file(source, kb_package / relative)
            file_count += 1
        for relative in ("com/__init__.py", "com/shizhuang/__init__.py"):
            source = kb_root / relative
            if not source.is_file():
                raise SystemExit(f"knowledge_base 必需文件缺失：{source}")
            _copy_file(source, kb_target / "kb_src" / relative)
            file_count += 1

        for relative in RAG_DEPLOY_FILES:
            source = DEPLOY_DIR / relative
            if not source.is_file():
                raise SystemExit(f"RAG 部署文件缺失：{source}")
            _copy_file(source, package_root / relative)
            file_count += 1

        for relative in DEPLOY_FILES:
            source = DEPLOY_DIR / relative
            if not source.is_file():
                raise SystemExit(f"部署文件缺失：{source}")
            _copy_file(source, package_root / "deploy" / relative)
            file_count += 1

        for dirname in DATASET_DIRS:
            source = PROJECT_ROOT / "datasets" / dirname
            if not source.is_dir():
                raise SystemExit(f"数据集目录缺失：{source}")
            file_count += _copy_tree(source, package_root / "datasets" / dirname)

        for relative in DATASET_FILES:
            source = PROJECT_ROOT / "datasets" / relative
            if not source.is_file():
                raise SystemExit(f"数据集必需文件缺失：{source}")
            _copy_file(source, package_root / "datasets" / relative)
            file_count += 1

        deploy_doc = (DEPLOY_DIR / "DEPLOY.flat.md").read_text(encoding="utf-8")
        deploy_doc = deploy_doc.replace("{{PACKAGE_NAME}}", package_name).replace(
            "{{VERSION}}", version
        )
        (package_root / "DEPLOY.md").write_text(deploy_doc, encoding="utf-8", newline="\n")
        file_count += 1

        archive = output_dir / f"{package_name}.zip"
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as zip_file:
            zip_file.writestr(f"{package_name}/", "")
            for path in sorted(package_root.rglob("*")):
                arcname = f"{package_name}/" + path.relative_to(package_root).as_posix()
                if path.is_dir():
                    zip_file.writestr(arcname + "/", "")
                else:
                    zip_file.write(path, arcname)

        checksum = _sha256(archive)
        (archive.with_suffix(archive.suffix + ".sha256")).write_text(
            f"{checksum}  {archive.name}\n", encoding="ascii"
        )

        print(f"打包完成：{archive}")
        size_kib = archive.stat().st_size / 1024
        print(f"版本：{version}；文件数：{file_count}；大小：{size_kib:.0f} KiB")
        print(f"SHA256：{checksum}")
        print(f"部署机：unzip -o {archive.name} && cd {package_name} && bash deploy.sh")
    finally:
        _remove_stage(stage)
    return archive


if __name__ == "__main__":
    build()
