"""Test, checkpoint-tag, push main to GitHub/Render, roll back, or pinpoint a breaking commit.

Usage:
    py -3 scripts/update_online.py -m "Describe change"   # test, commit, tag checkpoint, push
    py -3 scripts/update_online.py --list                 # list all commits & rollback tags
    py -3 scripts/update_online.py --pinpoint [GOOD_REF]  # git bisect with pytest to find breaking commit
    py -3 scripts/update_online.py --rollback <REF>       # backup HEAD, roll back main to REF, test & push
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _run(cmd: list[str], capture: bool = False, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, cwd=ROOT, text=True, capture_output=capture, check=check)


def list_checkpoints() -> int:
    out = _run(["git", "log", "--oneline", "--decorate", "HEAD"], capture=True).stdout.strip()
    print(out)
    return 0


def tag_head() -> str:
    count = _run(["git", "rev-list", "--count", "HEAD"], capture=True).stdout.strip()
    sha = _run(["git", "rev-parse", "--short", "HEAD"], capture=True).stdout.strip()
    tag = f"cp-{int(count):02d}-{sha}"
    _run(["git", "tag", "-f", tag, "HEAD"])
    return tag


def pinpoint(good_ref: str) -> int:
    head = _run(["git", "rev-parse", "--short", "HEAD"], capture=True).stdout.strip()
    print(f"==> Pinpointing regression between {good_ref} (good) and {head} (HEAD) via git bisect + pytest...")
    _run(["git", "bisect", "start", "HEAD", good_ref])
    try:
        res = _run(["git", "bisect", "run", sys.executable, "-m", "pytest", "tests", "-q"], check=False)
        return res.returncode
    finally:
        _run(["git", "bisect", "reset"], check=False)


def rollback(target_ref: str) -> int:
    dirty = _run(["git", "status", "--porcelain"], capture=True).stdout.strip()
    if dirty:
        print("Working tree has uncommitted changes; commit or stash before rolling back.", file=sys.stderr)
        return 1
    target_sha = _run(["git", "rev-parse", "--short", target_ref], capture=True).stdout.strip()
    head_sha = _run(["git", "rev-parse", "--short", "HEAD"], capture=True).stdout.strip()
    backup_tag = f"backup-pre-rollback-{head_sha}"
    _run(["git", "tag", "-f", backup_tag, "HEAD"])
    print(f"==> Saved current HEAD ({head_sha}) as tag {backup_tag}. Rolling back to {target_ref} ({target_sha})...")
    _run(["git", "reset", "--hard", target_ref])
    print("==> Running pytest on target commit before pushing...")
    if _run([sys.executable, "-m", "pytest", "tests"], check=False).returncode != 0:
        print(f"Target {target_ref} failed tests; restoring {backup_tag}.", file=sys.stderr)
        _run(["git", "reset", "--hard", backup_tag])
        return 1
    _run(["git", "push", "--porcelain", "--force-with-lease", "origin", "main"])
    _run(["git", "push", "--porcelain", "origin", "--tags"])
    print(f"==> Rolled back origin/main to {target_sha} (previous HEAD preserved at tag {backup_tag}).")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Test, tag, push, roll back, or pinpoint commits.")
    parser.add_argument("-m", "--message", default="", help="Commit pending changes with this message before pushing.")
    parser.add_argument("--list", action="store_true", help="List commits and rollback checkpoint tags on main.")
    parser.add_argument("--pinpoint", nargs="?", const="cp-12-ab16178", metavar="GOOD_REF",
                        help="Run git bisect + pytest from GOOD_REF to HEAD to pinpoint a breaking commit.")
    parser.add_argument("--rollback", metavar="REF", help="Roll back main to REF (tag or commit SHA), test, and push.")
    args = parser.parse_args()

    if args.list:
        return list_checkpoints()
    if args.pinpoint:
        return pinpoint(args.pinpoint)
    if args.rollback:
        return rollback(args.rollback)

    print("==> Running pytest suite...")
    _run([sys.executable, "-m", "pytest", "tests"])

    dirty = _run(["git", "status", "--porcelain"], capture=True).stdout.strip()
    if args.message:
        if dirty:
            _run(["git", "add", "-A"])
            _run(["git", "commit", "-m", args.message])
    elif dirty:
        print('Uncommitted changes found. Commit them first or re-run with -m "your commit message".', file=sys.stderr)
        return 1

    tag = tag_head()
    print(f"==> Tagged commit as {tag}; pushing main and tags to origin...")
    _run(["git", "push", "--porcelain", "origin", "main"])
    _run(["git", "push", "--porcelain", "origin", "--tags"])

    hook_url = os.environ.get("RENDER_DEPLOY_HOOK", "").strip()
    hook_file = ROOT / ".render_hook"
    if not hook_url and hook_file.exists():
        hook_url = hook_file.read_text(encoding="utf-8").strip()

    if hook_url:
        print("==> Triggering Render Deploy Hook...")
        req = urllib.request.Request(hook_url, data=b"", method="POST")
        with urllib.request.urlopen(req, timeout=20) as resp:
            body = resp.read().decode("utf-8", errors="replace").strip()
            print(f"Render response ({resp.status}): {body}")
    else:
        print("==> Push complete. Render updates via Auto-Deploy or GitHub secret RENDER_DEPLOY_HOOK.")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
