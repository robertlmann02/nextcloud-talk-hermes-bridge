#!/usr/bin/env python3
"""Build an App Store tarball for the Hermes Talk Bridge ExApp metadata."""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import tarfile
import tempfile
from pathlib import Path
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
APP_ID = "hermes_talk_bridge"

def version() -> str:
    tree = ET.parse(ROOT / "appinfo" / "info.xml")
    return tree.findtext("version") or "0.0.0"

def copy_if_exists(src: Path, dst: Path) -> None:
    if src.is_dir():
        shutil.copytree(src, dst)
    elif src.exists():
        shutil.copy2(src, dst)

def check_signature_hashes(stage: Path) -> None:
    """Reject stale/incomplete payload hashes; release signing also verifies cryptography with occ."""
    signature_path = stage / "appinfo/signature.json"
    try:
        signature = json.loads(signature_path.read_text())
        hashes = signature["hashes"]
        if not isinstance(hashes, dict) or not hashes:
            raise ValueError("empty signature hash map")
        if not signature.get("certificate") or not signature.get("signature"):
            raise ValueError("missing certificate or signature")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise ValueError(f"Invalid appinfo/signature.json: {exc}") from exc
    actual = {
        p.relative_to(stage).as_posix(): hashlib.sha512(p.read_bytes()).hexdigest()
        for p in stage.rglob("*") if p.is_file() and p != signature_path
    }
    errors = sorted(set(actual) ^ set(hashes))
    errors += sorted(name for name in set(actual) & set(hashes) if actual[name] != hashes[name])
    if errors:
        raise ValueError("Stale or incomplete signature hashes: " + ", ".join(errors))

def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output-dir", default="dist")
    parser.add_argument("--allow-unsigned", action="store_true", help="Build a pre-review package without appinfo/signature.json")
    args = parser.parse_args()
    if not args.allow_unsigned and not (ROOT / "appinfo" / "signature.json").exists():
        raise SystemExit("appinfo/signature.json missing. Sign with occ integrity:sign-app or pass --allow-unsigned for pre-review artifacts.")
    outdir = ROOT / args.output_dir
    outdir.mkdir(parents=True, exist_ok=True)
    ver = version()
    tar_path = outdir / f"{APP_ID}-{ver}.tar.gz"
    with tempfile.TemporaryDirectory() as td:
        stage = Path(td) / APP_ID
        stage.mkdir()
        for name in ["appinfo", "README.md", "CHANGELOG.md", "LICENSE", "SECURITY.md", "CONTRIBUTING.md", "EXAPP_SUBMISSION.md", "docs"]:
            copy_if_exists(ROOT / name, stage / name)
        if args.allow_unsigned:
            (stage / "appinfo/signature.json").unlink(missing_ok=True)
        else:
            try:
                check_signature_hashes(stage)
            except ValueError as exc:
                raise SystemExit(str(exc) + ". Re-sign the final staged payload before packaging.") from exc
        with tarfile.open(tar_path, "w:gz") as tf:
            tf.add(stage, arcname=APP_ID)
    sha = subprocess.check_output(["sha256sum", str(tar_path)], text=True).split()[0]
    (tar_path.with_suffix(tar_path.suffix + ".sha256")).write_text(f"{sha}  {tar_path.name}\n")
    print(tar_path)
    print(sha)

if __name__ == "__main__":
    main()
