"""Installer tests use isolated children and never touch the real client."""
import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

from spechub_bridge import cli, opencode1

spec = importlib.util.spec_from_file_location(
    "windows_install", Path(__file__).resolve().parents[1] / "scripts/windows/install.py"
)
installer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(installer)


def test_timeout_restores_previous_files(tmp_path, capfd):
    path = tmp_path / "existing.txt"
    path.write_text("original")
    script = tmp_path / "sleep.py"
    script.write_text("import time; time.sleep(30)")
    with pytest.raises(SystemExit, match="probe timed out"):
        with installer.rollback_on_error([path]):
            path.write_text("new")
            installer.call("probe", "script", script, timeout=0.3)
    assert path.read_text() == "original"
    out, _ = capfd.readouterr()
    assert out.index("probe (timeout") < out.index("Restoring previous files")


def test_installer_child_isolated_and_noninteractive(tmp_path, capfd):
    script = tmp_path / "child.py"
    script.write_text("""
import sys
assert sys.flags.isolated and sys.flags.utf8_mode
assert sys.stdin.read() == ''
assert sys.argv[1:] == ['two words']
if sys.platform == 'win32':
    assert '_wmi' in sys.modules and sys.modules['_wmi'] is None
print('child ran')
""")
    installer.call("script", "script", script, "two words")
    installer.call("module", "-m", "json.tool", "--help", quiet=True)
    out, _ = capfd.readouterr()
    assert "child ran" in out and "usage:" not in out
    with pytest.raises(SystemExit, match="bad module failed"):
        installer.call("bad module", "-m", "spechub_missing_module")


def test_version_probe_does_not_wait_for_pipe_eof(monkeypatch):
    monkeypatch.setattr(opencode1.shutil, "which", lambda _: "opencode")
    def probe(argv, **kw):
        assert kw["stdin"] == kw["stderr"] == subprocess.DEVNULL
        assert kw["timeout"] <= 10
        kw["stdout"].write(b"\xff v1.19.6\r\n")
        return subprocess.CompletedProcess(argv, 0)
    monkeypatch.setattr(subprocess, "run", probe)
    assert opencode1.detect_version() == "1.19.6"
    def timeout(argv, **kw):
        raise subprocess.TimeoutExpired(argv, kw["timeout"])
    monkeypatch.setattr(subprocess, "run", timeout)
    assert opencode1.detect_version() is None


def test_preview_offline_but_live_sync_still_guards_version(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    monkeypatch.setenv("SPECHUB_HOME", str(tmp_path / "hub"))
    monkeypatch.delenv("SPECHUB_CONFIG", raising=False)
    monkeypatch.setattr(opencode1, "detect_version", lambda: pytest.fail("unexpected CLI probe"))
    args = ["spechub", "sync", "--client", "opencode1"]
    monkeypatch.setattr(sys, "argv", [*args, "--opencode-dir", str(tmp_path / "preview")])
    with pytest.raises(SystemExit) as result:
        cli.main()
    assert result.value.code == 0
    monkeypatch.setattr(opencode1, "detect_version", lambda: "2.0.0")
    monkeypatch.setattr(sys, "argv", args)
    with pytest.raises(SystemExit) as result:
        cli.main()
    assert result.value.code == 2
    assert not (tmp_path / "opencode").exists()
