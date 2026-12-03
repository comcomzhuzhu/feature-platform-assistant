from pathlib import Path
import os
import tempfile

PROJECT_ROOT = Path(__file__).resolve().parents[1]
EXPECTED_TMP_DIR = PROJECT_ROOT / "qoder" / "tmp"


def test_python_tempdir_is_project_local() -> None:
    assert Path(tempfile.gettempdir()).resolve() == EXPECTED_TMP_DIR.resolve()
    assert Path(os.environ["TMP"]).resolve() == EXPECTED_TMP_DIR.resolve()
    assert Path(os.environ["TEMP"]).resolve() == EXPECTED_TMP_DIR.resolve()
    assert Path(os.environ["TMPDIR"]).resolve() == EXPECTED_TMP_DIR.resolve()


def test_named_temporary_file_uses_project_tempdir() -> None:
    with tempfile.NamedTemporaryFile() as handle:
        assert Path(handle.name).parent.resolve() == EXPECTED_TMP_DIR.resolve()
