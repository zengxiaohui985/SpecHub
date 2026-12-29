"""Assemble a windows-client checkout from a clean SpecHub source revision."""
from pathlib import Path
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]


def build(target: Path):
    if subprocess.check_output(["git", "status", "--porcelain"], cwd=ROOT):
        raise SystemExit("Build from a clean source checkout.")
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    target.mkdir(parents=True, exist_ok=True)
    if not (target / ".git").exists() and any(target.iterdir()):
        raise SystemExit("Use an empty staging directory or a windows-client checkout.")
    if (target / ".git").exists():
        branch = subprocess.check_output(["git", "branch", "--show-current"], cwd=target, text=True).strip()
        if branch != "windows-client" or subprocess.check_output(["git", "status", "--porcelain"], cwd=target):
            raise SystemExit("Use a clean windows-client checkout.")
    with tempfile.TemporaryDirectory() as tmp:
        for pkg in ("spechub-content", "spechub-bridge"):
            subprocess.run(["uv", "build", "--wheel", "--package", pkg, "--out-dir", tmp], cwd=ROOT, check=True)
        hashes = {}
        for path in Path(tmp).glob("*.whl"):
            if not path.name.endswith("-py3-none-any.whl"):
                raise ValueError(path.name)
            hashes[path.name] = hashlib.sha256(path.read_bytes()).hexdigest()
            shutil.copyfile(path, target / path.name)
        if len(hashes) != 2:
            raise ValueError("Expected exactly two client wheels.")
    for name in ("spechub_content", "spechub_bridge"):
        for old in target.glob(name + "-*.whl"):
            if old.name not in hashes:
                old.unlink()
    for name in ("install.py", "check_git.py", "README.md", "update.cmd"):
        shutil.copyfile(Path(__file__).with_name(name), target / name)
    (target / ".gitattributes").write_text("*.cmd text eol=crlf\n*.whl binary\n", encoding="ascii")
    (target / "release.json").write_text(json.dumps({"source": revision, "sha256": hashes}, indent=2) + "\n",
                                         encoding="utf-8")


if __name__ == "__main__":
    build(Path(sys.argv[1]).resolve())
