"""Update the two client wheels inside an existing SpecHub installation."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import sysconfig
import tempfile
from contextlib import contextmanager

HERE = Path(__file__).resolve().parent
PY = sys.executable
PACKAGES = ("spechub_content", "spechub_bridge")


def step(message):
    print(f"[SpecHub] {message}", flush=True)


# Only in the short-lived installer children. CPython's platform module falls
# back to native version information if optional WMI is unavailable. pip asks
# for this even for a local --no-index wheel install.
CHILD = """
import sys
if sys.platform == "win32":
    sys.modules["_wmi"] = None
import runpy
_, mode, target, *args = sys.argv
sys.argv = [target, *args]
if mode == "-m":
    runpy.run_module(target, run_name="__main__", alter_sys=True)
else:
    runpy.run_path(target, run_name="__main__")
"""


def call(label, mode, target, *args, quiet=False, timeout=60):
    step(f"{label} (timeout {timeout}s)")
    # No PIPE: an inherited writer in a Windows launcher must not block cleanup.
    proc = subprocess.Popen(
        [PY, "-I", "-X", "utf8", "-u", "-c", CHILD, mode, target, *args],
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL if quiet else None,
    )
    try:
        rc = proc.wait(timeout=timeout)
    except (subprocess.TimeoutExpired, KeyboardInterrupt) as exc:
        # Windows venv python.exe can be a redirector with a real child.
        if os.name == "nt" and proc.poll() is None:
            try:
                subprocess.run(
                    [Path(os.environ["SystemRoot"]) / "System32/taskkill.exe",
                     "/PID", str(proc.pid), "/T", "/F"],
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL, timeout=5,
                )
            except (OSError, KeyError, subprocess.TimeoutExpired):
                pass
        if proc.poll() is None:
            proc.kill()
        proc.wait(timeout=5)
        if isinstance(exc, KeyboardInterrupt):
            raise
        raise SystemExit(f"{label} timed out after {timeout}s.") from None
    if rc:
        raise SystemExit(f"{label} failed (exit {rc}).")


def check_release():
    manifest = json.loads((HERE / "release.json").read_text(encoding="utf-8"))
    wheels = []
    for name in PACKAGES:
        wheel, = HERE.glob(name + "-*.whl")
        if hashlib.sha256(wheel.read_bytes()).hexdigest() != manifest["sha256"][wheel.name]:
            raise ValueError(f"Checksum mismatch: {wheel.name}")
        wheels.append(wheel)
    print("SpecHub", manifest["source"], flush=True)
    return wheels


def copy(src, dst):
    dst.parent.mkdir(parents=True, exist_ok=True)
    if src.is_dir():
        shutil.copytree(src, dst, symlinks=True)
    else:
        shutil.copy2(src, dst)


@contextmanager
def rollback_on_error(paths):
    step("Backing up files")
    backup = Path(tempfile.mkdtemp(prefix="spechub-backup-"))
    saved = []
    for i, path in enumerate(dict.fromkeys(paths)):
        if path.is_symlink() or path.parent.is_symlink():
            raise ValueError(f"Refusing to replace a linked path: {path}")
        old = backup / str(i)
        if path.exists():
            copy(path, old)
        saved.append((path, old))
    try:
        yield
    except BaseException:
        print("Update failed. Restoring previous files.", flush=True)
        failures = []
        for path, old in reversed(saved):
            try:
                if path.is_dir():
                    shutil.rmtree(path)
                else:
                    path.unlink(missing_ok=True)
                if old.exists():
                    copy(old, path)
            except OSError as exc:
                failures.append(str(exc))
        if failures:
            (backup / "paths.json").write_text(json.dumps([str(p) for p, _ in saved]), encoding="utf-8")
            raise RuntimeError(f"Restore incomplete. Backup: {backup}. Errors: {failures}")
        shutil.rmtree(backup, ignore_errors=True)
        raise
    else:
        shutil.rmtree(backup, ignore_errors=True)


def main():
    if sys.prefix == sys.base_prefix or Path(sys.prefix).resolve() != (HERE.parent / ".venv").resolve():
        raise SystemExit("Run update.cmd inside the client folder of the existing installation.")
    wheels = check_release()
    site = Path(sysconfig.get_path("purelib"))
    scripts = Path(sysconfig.get_path("scripts"))
    installed = []
    for pkg, wheel in zip(PACKAGES, wheels):
        if not (site / pkg).is_dir():
            raise SystemExit(f"Existing client missing: {pkg}")
        installed.extend([site / pkg, *site.glob(pkg + "-*.dist-info"),
                          site / ("-".join(wheel.name.split("-")[:2]) + ".dist-info")])
    for name in ("spechub", "spechub-bridge"):
        installed.append(scripts / (name + (".exe" if os.name == "nt" else "")))
    cli = ("-m", "spechub_bridge.cli")
    # The old client's version probe can hang. The newly installed sync command
    # checks the CLI version before writing the real OpenCode directory.
    with rollback_on_error(installed):
        call("Installing local wheels", "-m", "pip", "install", "--disable-pip-version-check",
             "--no-index", "--no-input", "--no-cache-dir", "--no-deps", "--force-reinstall",
             *wheels, timeout=120)
        call("Checking dependencies", "-m", "pip", "check", "--disable-pip-version-check", "--no-input")
        call("Checking Git and Bridge", "script", HERE / "check_git.py")
        oc = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "opencode"
        # Compile into an isolated directory to identify exactly which skills and agents sync will replace.
        with tempfile.TemporaryDirectory(prefix="spechub-preview-") as tmp:
            preview = Path(tmp).resolve()
            call("Preparing OpenCode files", *cli, "sync", "--client", "opencode1",
                 "--opencode-dir", preview, quiet=True)
            files = [oc / p.relative_to(preview) for key in ("agents", "skills", "plugins")
                     for p in (preview / key).iterdir()]
        with rollback_on_error([oc / "opencode.json", *files]):
            call("Checking OpenCode 1.x and syncing", *cli, "sync", "--client", "opencode1", quiet=True)
            call("Checking server and OpenCode", *cli, "doctor", "--client", "opencode1")
    print("SpecHub updated. Restart OpenCode 1.x.")


if __name__ == "__main__":
    main()
