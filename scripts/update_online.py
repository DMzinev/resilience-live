"""Run tests, push main to GitHub, and trigger Render Deploy Hook if configured.

Usage:
    py -3 scripts/update_online.py
    py -3 scripts/update_online.py -m "Describe your change"

Reads the Render Deploy Hook URL from RENDER_DEPLOY_HOOK env var or a gitignored
.render_hook file in the repository root. Never commit the hook URL to git.
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _run(cmd: list[str], capture: bool = False) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, cwd=ROOT, text=True, capture_output=capture, check=True)


def main() -> int:
    parser = argparse.ArgumentParser(description="Test, push main, and update Render online.")
    parser.add_argument("-m", "--message", default="", help="Commit all pending changes with this message before pushing.")
    args = parser.parse_args()

    print("==> Running pytest suite...")
    _run([sys.executable, "-m", "pytest", "tests"])

    dirty = _run(["git", "status", "--porcelain"], capture=True).stdout.strip()
    if args.message:
        if dirty:
            _run(["git", "add", "-A"])
            _run(["git", "commit", "-m", args.message])
    elif dirty:
        print("Uncommitted changes found. Commit them first or re-run with -m \"your commit message\".", file=sys.stderr)
        return 1

    print("==> Pushing to origin/main...")
    _run(["git", "push", "--porcelain", "origin", "main"])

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
