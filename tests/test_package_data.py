"""Check assets in the built distribution, not just in the source tree."""

import importlib.util
import shutil
import subprocess
import sys
from pathlib import Path
from zipfile import ZipFile


def test_favicon_is_in_wheel(tmp_path):
    root = Path(__file__).resolve().parents[1]
    build_python = sys.executable
    if importlib.util.find_spec("setuptools") is None:
        build_python = shutil.which("python")
        assert build_python is not None, "A local Python with setuptools is required"
        check = subprocess.run(
            [build_python, "-c", "import setuptools"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        assert check.returncode == 0, check.stderr
    result = subprocess.run(
        [
            build_python,
            "-m",
            "pip",
            "wheel",
            "--no-index",
            "--no-deps",
            "--no-build-isolation",
            "--wheel-dir",
            str(tmp_path),
            str(root),
        ],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    wheels = list(tmp_path.glob("lg_tv_manager-*.whl"))
    assert len(wheels) == 1
    with ZipFile(wheels[0]) as wheel:
        assert "lg_tv_manager/static/favicon.svg" in wheel.namelist()
        assert wheel.read("lg_tv_manager/static/favicon.svg") == (
            root / "src/lg_tv_manager/static/favicon.svg"
        ).read_bytes()
