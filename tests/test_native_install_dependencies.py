"""Dependency diagnostics; wheel/real-PM tests opt in without changing Hermes.

TALK_NATIVE_INSTALL_ACCEPTANCE=1 enables a real wheel build/install into scratch
venvs, plus the installed Hermes manifest/PM readers. No gateway is started.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

from nextcloud_talk_hermes_bridge import hermes_cron_install as installer

ROOT = Path(__file__).resolve().parents[1]


def test_check_never_uses_install_or_repository_target(capsys):
    report = {"ready": False, "reason": "bridge_distribution_not_installed"}
    with patch.object(installer, "native_dependency_readiness", return_value=report) as check, \
            patch.object(installer, "install", side_effect=AssertionError("must not install")), \
            patch.object(installer, "_target", side_effect=AssertionError("must not inspect target")):
        assert installer.main(["--check-native-dependencies", "--gateway-python", "/not/real/python"]) == 1
    check.assert_called_once_with(Path("/not/real/python"))
    assert json.loads(capsys.readouterr().out) == report


def test_ready_check_exit_status(capsys):
    with patch.object(installer, "native_dependency_readiness", return_value={"ready": True}):
        assert installer.main(["--check-native-dependencies", "--gateway-python", sys.executable]) == 0
    assert json.loads(capsys.readouterr().out)["ready"] is True


@pytest.mark.parametrize("args", [
    ["--check-native-dependencies"],
    ["--check-native-dependencies", "--apply", "--gateway-python", "/python"],
    ["--check-native-dependencies", "--dry-run", "--gateway-python", "/python"],
    ["--check-native-dependencies", "--rollback", "/backup", "--gateway-python", "/python"],
    ["--gateway-python", "/python"],
])
def test_cli_rejects_ambiguous_or_mutating_modes(args):
    with pytest.raises(SystemExit) as error:
        installer.main(args)
    assert error.value.code == 2


def test_probe_removes_ambient_paths_and_preserves_venv_executable(monkeypatch):
    monkeypatch.setenv("PYTHONPATH", str(ROOT))
    monkeypatch.setenv("PYTHONHOME", "/bad/inherited/home")
    before = dict(os.environ)
    with patch.object(installer.subprocess, "run", return_value=subprocess.CompletedProcess(
            [], 0, '{"ready": false, "reason": "absent"}', "")) as run:
        report = installer.native_dependency_readiness(Path("/selected/venv/bin/python"))
    argv = run.call_args.args[0]
    options = run.call_args.kwargs
    assert argv[:4] == ["/selected/venv/bin/python", "-I", "-B", "-c"]
    assert "PYTHONPATH" not in options["env"] and "PYTHONHOME" not in options["env"]
    assert options["cwd"] == "/" and options["timeout"] == 15
    assert os.environ == before
    assert report["ready"] is False
    assert any("hermes plugins enable" in step for step in report["next_steps"])
    assert any("hermes pm install" in step for step in report["next_steps"])


@pytest.mark.parametrize("outcome,reason", [
    (OSError("not found"), "gateway_interpreter_probe_unavailable:OSError"),
    (subprocess.TimeoutExpired("python", 1), "gateway_interpreter_probe_timed_out"),
    (subprocess.CompletedProcess([], 1, "", "private launcher details"), "gateway_interpreter_probe_failed"),
    (subprocess.CompletedProcess([], 0, "not JSON", ""), "gateway_interpreter_probe_unavailable:JSONDecodeError"),
    (subprocess.CompletedProcess([], 0, '{"ready": "yes"}', ""), "gateway_interpreter_probe_unavailable:ValueError"),
])
def test_probe_errors_fail_closed_without_echoing_child_output(outcome, reason):
    with patch.object(installer.subprocess, "run", side_effect=outcome if isinstance(outcome, Exception) else None,
                      return_value=None if isinstance(outcome, Exception) else outcome):
        report = installer.native_dependency_readiness(Path("/python"), timeout=1)
    assert report["ready"] is False and report["reason"] == reason
    assert "private launcher details" not in json.dumps(report)


@pytest.fixture(scope="module")
def wheel_environments(tmp_path_factory):
    if os.environ.get("TALK_NATIVE_INSTALL_ACCEPTANCE") != "1":
        pytest.skip("opt in with TALK_NATIVE_INSTALL_ACCEPTANCE=1 (uv, build dependencies and actual Hermes required)")
    uv = shutil.which("uv")
    assert uv, "uv required for isolated wheel build/install; no shared environment changes"
    area = tmp_path_factory.mktemp("native-wheel")
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "LANG": "C.UTF-8",
           "HOME": str(area / "home"), "HERMES_HOME": str(area / "home" / "test-profile"),
           "TMPDIR": str(area / "tmp"), "HERMES_INSTALL_STATE_DIR": str(area / "pm"),
           "HERMES_RUNTIME_DIR": str(area / "runtime"), "HERMES_DISABLE_LAZY_INSTALLS": "1",
           "UV_CACHE_DIR": str(area / "uv-cache"), "UV_PYTHON_DOWNLOADS": "never"}
    for key in ("HOME", "HERMES_HOME", "TMPDIR", "HERMES_INSTALL_STATE_DIR", "HERMES_RUNTIME_DIR"):
        Path(env[key]).mkdir(parents=True)
    snapshot = area / "source"
    shutil.copytree(ROOT, snapshot, ignore=shutil.ignore_patterns(
        ".git", "__pycache__", ".pytest_cache", "*.egg-info", ".venv", "build", "dist"))

    def run(argv, **kwargs):
        child = subprocess.run(argv, env=env, cwd=area, text=True, capture_output=True, timeout=180, check=False, **kwargs)
        assert child.returncode == 0, child.stdout + "\n" + child.stderr
        return child

    run([uv, "build", "--wheel", "--python", sys.executable, "--out-dir", str(area / "wheels"), str(snapshot)])
    wheels = list((area / "wheels").glob("*.whl"))
    assert len(wheels) == 1
    interpreters = {}
    for name in ("empty", "installed"):
        venv = area / name
        run([sys.executable, "-I", "-m", "venv", "--without-pip", str(venv)])
        interpreters[name] = venv / "bin" / "python"
    run([uv, "pip", "install", "--python", str(interpreters["installed"]), "--no-deps", "--no-index", str(wheels[0])])
    return area, env, interpreters


def test_actual_uninstalled_interpreter_does_not_pass_from_checkout_or_pythonpath(wheel_environments, monkeypatch):
    _, env, interpreters = wheel_environments
    # Inner monkeypatch must unwind before the outer environment restoration.
    with patch.dict(os.environ, env, clear=True), monkeypatch.context() as scoped:
        scoped.setenv("PYTHONPATH", str(ROOT))
        scoped.chdir(ROOT)
        report = installer.native_dependency_readiness(interpreters["empty"])
    assert report["ready"] is False
    assert report["reason"] == "bridge_distribution_not_installed"


def test_actual_installed_wheel_resolves_without_checkout_or_pythonpath(wheel_environments):
    area, env, interpreters = wheel_environments
    with patch.dict(os.environ, env, clear=True):
        report = installer.native_dependency_readiness(interpreters["installed"])
    assert report["ready"] is True, report
    assert report["version"] == "1.1.1"
    origin = Path(report["package_origin"])
    assert origin.is_relative_to(area / "installed") and not origin.is_relative_to(ROOT)
    # Genuine import gate is separate from the passive, non-executing diagnostic.
    child = subprocess.run([str(interpreters["installed"]), "-I", "-B", "-c",
                            ("from nextcloud_talk_hermes_bridge.native_config import NativeConfig; "
                            "from nextcloud_talk_hermes_bridge.native_transport import NativeTransport; "
                            "print('INSTALLED_WHEEL_NATIVE_IMPORT_CONFIRMED')")],
                           env=env, cwd=area, text=True, capture_output=True, timeout=30, check=False)
    assert child.returncode == 0, child.stdout + child.stderr
    assert "INSTALLED_WHEEL_NATIVE_IMPORT_CONFIRMED" in child.stdout
    assert not list((area / "home").rglob("*.db"))


@pytest.mark.parametrize("mutation,reason", [
    ("version", "incompatible_package_version"),
    ("editable", "editable_checkout_not_supported"),
    ("missing_module", "native_module_missing:native_config"),
    ("missing_api", "native_api_missing:native_config"),
])
def test_actual_installed_wheel_incompatible_payloads_fail(wheel_environments, mutation, reason):
    _, env, interpreters = wheel_environments
    with patch.dict(os.environ, env, clear=True):
        good = installer.native_dependency_readiness(interpreters["installed"])
        assert good["ready"], good
        package = Path(good["package_origin"]).parent
        dist = next(package.parent.glob("nextcloud_talk_hermes_bridge-*.dist-info"))
        if mutation == "version":
            target = dist / "METADATA"
            content = target.read_bytes().replace(b"Version: 1.1.1", b"Version: 9.0.0")
        elif mutation == "editable":
            target = dist / "direct_url.json"
            content = b'{"url":"file:///checkout","dir_info":{"editable":true}}'
        else:
            target = package / "native_config.py"
            content = None if mutation == "missing_module" else b"# no NativeConfig API\n"
        original = target.read_bytes() if target.exists() else None
        try:
            if content is None:
                target.unlink()
            else:
                target.write_bytes(content)
            report = installer.native_dependency_readiness(interpreters["installed"])
            assert report["ready"] is False and report["reason"] == reason, report
        finally:
            if original is None:
                target.unlink(missing_ok=True)
            else:
                target.write_bytes(original)


def test_actual_diagnostic_does_not_execute_installed_package_code(wheel_environments):
    _, env, interpreters = wheel_environments
    with patch.dict(os.environ, env, clear=True):
        good = installer.native_dependency_readiness(interpreters["installed"])
        assert good["ready"], good
        target = Path(good["package_origin"])
        original = target.read_bytes()
        try:
            target.write_text("raise RuntimeError('diagnostic executed package code')\n")
            assert installer.native_dependency_readiness(interpreters["installed"])["ready"] is True
        finally:
            target.write_bytes(original)


def test_actual_pth_checkout_shadow_is_not_an_installed_dependency(wheel_environments):
    _, env, interpreters = wheel_environments
    with patch.dict(os.environ, env, clear=True):
        good = installer.native_dependency_readiness(interpreters["installed"])
        assert good["ready"], good
        package = Path(good["package_origin"]).parent
        hidden = package.with_name("hidden-package")
        path_hook = package.parent / "test-checkout-shadow.pth"
        package.rename(hidden)
        try:
            path_hook.write_text(str(ROOT) + "\n")
            report = installer.native_dependency_readiness(interpreters["installed"])
            assert report["ready"] is False and report["reason"] == "checkout_package_not_supported", report
        finally:
            path_hook.unlink(missing_ok=True)
            hidden.rename(package)


def test_manifest_with_actual_hermes_pm_readers(wheel_environments):
    # Imports only inside the opt-in test: no environment-sensitive collection.
    from hermes_cli.plugins_manifest import parse_manifest_file
    from pm.plugin_declarations import read_python_declaration

    directory = ROOT / "hermes_plugins" / "nextcloud_talk"
    manifest = parse_manifest_file(directory / "plugin.yaml", directory, "project", "platforms")
    assert manifest is not None
    assert manifest.manifest_version == 2 and manifest.kind == "platform"
    assert manifest.requires_env == [], "native mode must not require legacy bearer credentials"
    assert manifest.python_dependencies == [installer.NATIVE_PACKAGE_REQUIREMENT]
    declaration = read_python_declaration(directory)
    assert declaration.requirements == (installer.NATIVE_PACKAGE_REQUIREMENT,)
    assert "extra.mode=native" in manifest.description
