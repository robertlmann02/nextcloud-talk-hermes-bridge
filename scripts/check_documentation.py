#!/usr/bin/env python3
"""Offline, standard-library documentation gate; diagnostics never include matched values.

Checks repository Markdown (including hidden templates), not rendered remote sites.
Fenced examples do not define headings or links, but remain privacy-scanned.
This is a conservative regression guard, not a complete secret/security audit.
"""
from __future__ import annotations

import argparse
from collections import Counter
from html import unescape
from pathlib import Path
import re
import subprocess
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parents[1]
REQUIRED_DOCS = (
    "README.md", "CHANGELOG.md", "CONTRIBUTING.md", "CODE_OF_CONDUCT.md", "SECURITY.md",
    "EXAPP_SUBMISSION.md", "docs/installation.md", "docs/configuration.md",
    "docs/architecture.md", "docs/developer-guide.md", "docs/privacy.md",
    "docs/operator-policy.md", "docs/media-backends.md", "docs/automation.md",
    "docs/context-isolation.md", "docs/talk-events.md", "docs/upgrade.md",
    "docs/troubleshooting.md", "docs/native-installation.md", "docs/native-feature-status.md",
    "docs/telegram-parity-baseline.md", "docs/documentation-style-guide.md",
)
ROOT_DOCS = {Path(name).name for name in REQUIRED_DOCS if "/" not in name} | {
    "NEXTCLOUD_AI_CONTEXT_PHASE1.md",
}
# Project ownership, repository URLs and API identifiers are public, not deployment IDs.
# Construct the private account pattern without embedding a real deployment path.
PERSONAL = (
    ("personal-home-path", re.compile(r"/home/" + r"robertlmann0[2](?:/|\b)", re.I)),
    ("personal-deployment-host", re.compile(r"\b(?:[\w-]+\.)*mannindustries\.(?:net|com|org)\b", re.I)),
)
CREDENTIALS = (
    ("private-key", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----")),
    ("provider-token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{40,}|sk-(?:proj-|ant-)?[A-Za-z0-9_-]{24,}|AKIA[A-Z0-9]{16})\b")),
    ("url-credentials", re.compile(r"https?://[^\s/:@]+:([^\s/@]+)@", re.I)),
    ("credential-assignment", re.compile(
        r'''(?ix)["']?\b(?:[a-z][a-z0-9_]*_)?(?:password|passwd|secret|api_key|access_token|auth_token|bot_token|deliver_token)["']?\s*(?:=|:\s*(?=["']))\s*["']?([^\s"'`,;}]+)''')),
    ("bearer-credential", re.compile(r'''\bAuthorization["']?\s*:\s*["']?Bearer\s+([^\s"'`]+)''', re.I)),
)


def placeholder(value: str) -> bool:
    """Exclude explicit examples, variable references and code expressions, not entropy."""
    value = value.rstrip(".)")
    return (
        not value or value.lower() in {"none", "null", "true", "false"}
        or value.startswith(("$", "<", "{", "os.", "self.", "config.", "str(", "bytes("))
        or bool(re.search(r"(?i)(?:^|[-_])(?:example|placeholder|replace|changeme|your|dummy)(?:[-_]|$)", value))
        or bool(re.fullmatch(r"[A-Z][A-Z_]*(?:_SECRET|_TOKEN|_KEY|_PASSWORD)", value))
    )


def privacy_findings(text: str) -> list[tuple[int, str]]:
    """Return line/category only; no source snippets or credential values."""
    findings = []
    for number, line in enumerate(text.splitlines(), 1):
        for category, pattern in PERSONAL:
            if pattern.search(line):
                findings.append((number, category))
        for category, pattern in CREDENTIALS:
            for match in pattern.finditer(line):
                value = match.group(1) if match.lastindex else match.group()
                if not placeholder(value):
                    findings.append((number, category))
    return sorted(set(findings))


def visible_lines(text: str) -> list[tuple[int, str]]:
    """Suppress fenced blocks, HTML comments and indented code, retaining line numbers."""
    text = re.sub(r"<!--.*?-->", lambda m: "\n" * m.group().count("\n"), text, flags=re.S)
    lines = []
    fence = None
    for number, line in enumerate(text.splitlines(), 1):
        marker = re.match(r"^ {0,3}(`{3,}|~{3,})", line)
        if marker:
            run = marker.group(1)
            if fence is None:
                fence = run
            elif run[0] == fence[0] and len(run) >= len(fence) and not line[marker.end():].strip():
                fence = None
            continue
        if fence is None and not line.startswith(("    ", "\t")):
            lines.append((number, line))
    return lines


def slug(text: str) -> str:
    text = re.sub(r"!?(?:\[([^\]]+)\])\([^)]*\)", r"\1", text)
    text = re.sub(r"<[^>]*>", "", text)
    text = unescape(text).lower()
    text = re.sub(r"[^\w\- ]", "", text)
    return text.replace(" ", "-")


def headings(text: str) -> list[tuple[int, int, str]]:
    lines = visible_lines(text)
    result = []
    for index, (number, line) in enumerate(lines):
        match = re.match(r"^ {0,3}(#{1,6})\s+(.+?)\s*#*\s*$", line)
        if match:
            result.append((number, len(match.group(1)), match.group(2)))
        elif index and re.fullmatch(r" {0,3}(?:=+|-+)\s*", line):
            previous_number, previous = lines[index - 1]
            if previous.strip() and previous_number == number - 1:
                result.append((previous_number, 1 if line.strip()[0] == "=" else 2, previous.strip()))
    return result


def anchors(text: str) -> set[str]:
    result = set()
    for _, _, title in headings(text):
        base = slug(title)
        anchor, suffix = base, 0
        while anchor in result:
            suffix += 1
            anchor = f"{base}-{suffix}"
        result.add(anchor)
    for _, line in visible_lines(text):
        result.update(re.findall(r'''\b(?:id|name)=["']([^"']+)["']''', line))
    return result


def links(text: str) -> list[tuple[int, str]]:
    lines = [(n, re.sub(r"(`+).*?\1", "", line)) for n, line in visible_lines(text)]
    refs = {}
    result = []
    for number, line in lines:
        definition = re.match(r'^ {0,3}\[([^\]]+)\]:\s*(?:<([^>]+)>|(\S+))', line)
        if definition:
            target = definition.group(2) or definition.group(3)
            refs[" ".join(definition.group(1).lower().split())] = target
            result.append((number, target))
    for number, line in lines:
        if re.match(r"^ {0,3}\[[^\]]+\]:", line):
            continue
        # Balanced parentheses are accepted in ordinary Markdown destinations.
        for match in re.finditer(r'\]\(\s*(?:<([^>]+)>|((?:[^\s()]|\([^()]*\))+))(?:\s+["\'][^\n]*?["\'])?\s*\)', line):
            result.append((number, match.group(1) or match.group(2)))
        for match in re.finditer(r"!?\[([^\]]+)\](?:\[([^\]]*)\])?(?!\()", line):
            label = match.group(2) or match.group(1)
            key = " ".join(label.lower().split())
            if key in refs:
                result.append((number, refs[key]))
            elif match.group(2) is not None:
                result.append((number, "!undefined-reference!"))
    return result


def repository_files(root: Path) -> list[Path]:
    output = subprocess.check_output(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"], cwd=root,
    )
    return sorted({root / name.decode() for name in output.split(b"\0") if name})


def check(root: Path, files: list[Path]) -> list[str]:
    issues = []
    for name in REQUIRED_DOCS:
        if not (root / name).is_file():
            issues.append(f"{name}:1: missing-required-document")
    documents = {path: path.read_text(encoding="utf-8") for path in files if path.suffix.lower() == ".md" and path.is_file()}
    anchor_cache = {path: anchors(text) for path, text in documents.items()}
    for path, text in documents.items():
        relative = path.relative_to(root).as_posix()
        if (relative.startswith("docs/") and not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*\.md", path.name)) or (path.parent == root and path.name not in ROOT_DOCS):
            issues.append(f"{relative}:1: noncanonical-document-name")
        seen = Counter()
        parent = ""
        for number, line in visible_lines(text):
            if re.search(r"\b(?:NextCloud Talk Hermes Bridge|Nextcloud Hermes Talk Bridge|Nextcloud Talk Hermes bridge)\b", line):
                issues.append(f"{relative}:{number}: inconsistent-product-name")
            if line.rstrip() != line and not line.endswith("  "):
                issues.append(f"{relative}:{number}: trailing-whitespace")
            if re.match(r"^ {0,3}#{1,6}[^#\s]", line):
                issues.append(f"{relative}:{number}: malformed-heading")
        for number, level, title in headings(text):
            if level == 2:
                parent = title
            # Changelog categories intentionally recur under different versions.
            key = (parent if relative == "CHANGELOG.md" and level >= 3 else "", slug(title))
            seen[key] += 1
            if seen[key] > 1:
                issues.append(f"{relative}:{number}: duplicate-heading")
        for number, category in privacy_findings(text):
            issues.append(f"{relative}:{number}: {category}")
        for number, destination in links(text):
            if destination == "!undefined-reference!":
                issues.append(f"{relative}:{number}: undefined-link-reference")
                continue
            try:
                url = urlsplit(unescape(destination))
            except ValueError:
                issues.append(f"{relative}:{number}: invalid-link")
                continue
            if url.scheme or url.netloc or destination.startswith("//"):
                continue
            target = ((root if url.path.startswith("/") else path.parent) / unquote(url.path).lstrip("/")).resolve() if url.path else path
            if not target.is_relative_to(root):
                issues.append(f"{relative}:{number}: link-outside-repository")
            elif not target.exists():
                issues.append(f"{relative}:{number}: missing-link-target")
            elif url.fragment and target.suffix.lower() == ".md":
                if target not in anchor_cache:
                    anchor_cache[target] = anchors(target.read_text(encoding="utf-8"))
                if unquote(url.fragment) not in anchor_cache[target]:
                    issues.append(f"{relative}:{number}: missing-link-anchor")
    return sorted(set(issues))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT, help="Git repository root (default: script's repository)")
    args = parser.parse_args()
    root = args.root.resolve()
    try:
        issues = check(root, repository_files(root))
    except (OSError, UnicodeError, subprocess.CalledProcessError) as exc:
        print(f"Documentation check could not complete: {type(exc).__name__}")
        return 2
    for issue in issues:
        print(issue)
    print(f"Documentation check: {len(issues)} issue(s)")
    return bool(issues)


if __name__ == "__main__":
    raise SystemExit(main())
