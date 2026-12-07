"""打包脚本失败路径不得残留 staging 目录。"""

import subprocess
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def _run_packaging(script: str, output: Path, kb_root: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            sys.executable,
            str(PROJECT_ROOT / "deploy" / script),
            "--kb-root",
            str(kb_root),
            "--output",
            str(output),
        ],
        cwd=PROJECT_ROOT,
        capture_output=True,
        text=True,
    )


def test_build_package_failure_leaves_no_staging(tmp_path: Path) -> None:
    """空 knowledge_base 会在 staging 建好之后失败，目录必须被清掉。"""
    kb_root = tmp_path / "kb"
    kb_root.mkdir()
    output = tmp_path / "out"

    result = _run_packaging("build_package.py", output, kb_root)

    assert result.returncode != 0
    assert list(output.glob(".build-*")) == []


def test_build_deploy_zip_failure_leaves_no_staging(tmp_path: Path) -> None:
    kb_root = tmp_path / "kb"
    kb_root.mkdir()
    output = tmp_path / "out"

    result = _run_packaging("build_deploy_zip.py", output, kb_root)

    assert result.returncode != 0
    assert list(output.glob(".build-deploy-*")) == []
