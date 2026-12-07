"""pyproject.toml (pip install -e .) and the requirements files (Docker image,
CI) must describe the same worker: same dependencies, every module packaged."""
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PYPROJECT = tomllib.loads((ROOT / "pyproject.toml").read_text())


def _requirements(name: str) -> list[str]:
    lines = [line.split("#", 1)[0].strip() for line in (ROOT / name).read_text().splitlines()]
    return sorted(line.replace(" ", "").lower() for line in lines if line and not line.startswith("-r "))


def _normalised(requirements: list[str]) -> list[str]:
    return sorted(r.replace(" ", "").lower() for r in requirements)


def test_runtime_dependencies_match_requirements_txt():
    assert _normalised(PYPROJECT["project"]["dependencies"]) == _requirements("requirements.txt")


def test_dev_dependencies_match_requirements_dev_txt():
    dev = PYPROJECT["project"]["optional-dependencies"]["dev"]
    assert _normalised(dev) == _requirements("requirements-dev.txt")
    assert "-r requirements.txt" in (ROOT / "requirements-dev.txt").read_text().splitlines()


def test_every_module_of_the_worker_is_packaged():
    modules = sorted(p.stem for p in ROOT.glob("*.py"))
    assert sorted(PYPROJECT["tool"]["setuptools"]["py-modules"]) == modules
