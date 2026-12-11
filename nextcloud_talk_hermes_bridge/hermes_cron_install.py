"""Auditable, rollback-capable installer; never enables plugins or restarts Hermes."""
from __future__ import annotations

import argparse
import ast
import fcntl
import hashlib
import os
import shutil
import stat
import tempfile
from pathlib import Path


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[1]


def _plugin_src() -> Path:
    # Both wheels and source installs carry this sibling package.
    return _repo_root() / "hermes_plugins" / "nextcloud_talk"


def _default_hermes_repo() -> Path:
    for candidate in (Path.cwd(), Path.cwd() / "hermes-agent", Path.home() / ".hermes/hermes-agent"):
        if (candidate / "cron/scheduler.py").is_file() and (candidate / "plugins/platforms").is_dir():
            return candidate
    return Path.home() / ".hermes/hermes-agent"


def _no_links(path: Path) -> None:
    for item in (path, *path.parents):
        if item.is_symlink():
            raise ValueError(f"Refusing symlink path: {item}")


def _inventory(root: Path) -> dict[str, str]:
    _no_links(root)
    result = {}
    for path in sorted(root.rglob("*")):
        if "__pycache__" in path.parts:
            continue
        mode = path.lstat().st_mode
        if stat.S_ISLNK(mode) or not (stat.S_ISREG(mode) or stat.S_ISDIR(mode)):
            raise ValueError(f"Refusing symlink/special file: {path}")
        if path.is_file():
            result[path.relative_to(root).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    return result


def _verify(root: Path) -> dict[str, str]:
    inventory = _inventory(root)
    for required in ("__init__.py", "adapter.py", "plugin.yaml"):
        if required not in inventory or not (root / required).stat().st_size:
            raise ValueError(f"Incomplete plugin: missing/empty {required}")
    for name in inventory:
        if name.endswith(".py"):
            ast.parse((root / name).read_text(encoding="utf-8"), filename=name)
    # Do not import/execute staged plugin code and do not need a YAML dependency.
    if "kind: platform" not in (root / "plugin.yaml").read_text(encoding="utf-8"):
        raise ValueError("Expected a platform plugin manifest")
    return inventory


def _target(hermes_repo: Path) -> Path:
    repo = hermes_repo.expanduser().absolute()
    _no_links(repo)
    if not (repo / "cron/scheduler.py").is_file():
        raise ValueError(f"Hermes Agent repo not found or invalid: {repo}")
    target = repo / "plugins/platforms/nextcloud_talk"
    _no_links(target)
    return target


def _private_tree(root: Path) -> None:
    root.chmod(0o700)
    for path in root.rglob("*"):
        path.chmod(0o700 if path.is_dir() else 0o600)


def _sync_parent(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _replace(target: Path, source: Path, *, preserve: bool) -> None:
    """Stage/validate first, rename old tree privately, restore on publish failure.

    Cooperating installers serialize via flock. Operators must quiesce the gateway
    for the short two-rename publication interval; this is not rename-exchange.
    """
    parent = target.parent
    parent.mkdir(parents=True, exist_ok=True)
    lock_path = parent / ".nextcloud_talk-install.lock"
    _no_links(lock_path)
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        _no_links(target)
        desired = _verify(source)
        current = _inventory(target) if target.exists() else {}
        if preserve and all(current.get(name) == digest for name, digest in desired.items()):
            print(f"Already current: {target}")
            return
        backup_root = parent / ".nextcloud_talk-backups"
        _no_links(backup_root)
        backup_root.mkdir(mode=0o700, exist_ok=True)
        backup_root.chmod(0o700)
        stage = Path(tempfile.mkdtemp(prefix=".nextcloud_talk-stage-", dir=parent))
        backup = None
        try:
            if preserve and target.exists():
                shutil.copytree(target, stage, dirs_exist_ok=True, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
            shutil.copytree(source, stage, dirs_exist_ok=True, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
            _private_tree(stage)
            staged = _verify(stage)
            if any(staged.get(name) != digest for name, digest in desired.items()):
                raise ValueError("Staged plugin hash verification failed")
            for name in staged:
                with (stage / name).open("rb") as stream:
                    os.fsync(stream.fileno())
            if target.exists():
                container = Path(tempfile.mkdtemp(prefix="backup-", dir=backup_root))
                backup = container / "nextcloud_talk"
                target.rename(backup)
                print(f"Private rollback backup: {backup}")
            try:
                _sync_parent(parent)
                stage.rename(target)
                _sync_parent(parent)
                if _verify(target) != staged:
                    raise ValueError("Published plugin hash verification failed")
            except BaseException:
                if target.exists():
                    shutil.rmtree(target)
                if backup is not None:
                    backup.rename(target)
                    _sync_parent(parent)
                raise
        finally:
            if stage.exists():
                shutil.rmtree(stage)


def install(hermes_repo: Path, *, dry_run: bool = False) -> Path:
    target = _target(hermes_repo)
    source = _plugin_src()
    _verify(source)
    if target.exists():
        _inventory(target)
    if dry_run:
        print(f"Audit only: would stage/verify {source} -> {target}; existing extras preserved")
        return target
    _replace(target, source, preserve=True)
    print("Plugin files installed; no config, enablement, environment, or service changed.")
    print("Inspect the selected profile with hermes plugins list; explicitly enable the reported plugin ID.")
    return target


def rollback(hermes_repo: Path, backup: Path, *, dry_run: bool = True) -> Path:
    target = _target(hermes_repo)
    backup = backup.expanduser().absolute()
    _no_links(backup)
    expected = target.parent / ".nextcloud_talk-backups"
    if backup.parent.parent != expected or backup.name != "nextcloud_talk":
        raise ValueError("Rollback must name a backup printed by this installer")
    _verify(backup)
    if dry_run:
        print(f"Audit only: would restore {backup} -> {target}")
    else:
        _replace(target, backup, preserve=False)
    return target


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hermes-repo", default=str(_default_hermes_repo()))
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--apply", action="store_true", help="Explicitly authorize file installation/restore")
    mode.add_argument("--dry-run", action="store_true", help="Audit only (the default)")
    parser.add_argument("--rollback", type=Path, help="Restore a printed private backup path; requires --apply")
    args = parser.parse_args(argv)
    try:
        if args.rollback:
            rollback(Path(args.hermes_repo), args.rollback, dry_run=not args.apply)
        else:
            install(Path(args.hermes_repo), dry_run=not args.apply)
    except (OSError, ValueError, SyntaxError) as exc:
        parser.exit(1, f"Installation failed safely: {exc}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
