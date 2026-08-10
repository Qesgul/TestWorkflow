#!/usr/bin/env python3
"""锁定一个 Git 分支区间，输出可复核的代码审查范围。"""

import argparse
import hashlib
import json
import subprocess
from pathlib import Path


def git(repo: Path, *args: str) -> bytes:
    completed = subprocess.run(
        ["git", "-C", str(repo), *args],
        check=False,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    if completed.returncode:
        raise ValueError(completed.stderr.decode("utf-8", errors="replace").strip())
    return completed.stdout


def capture_scope(repo: Path, base_ref: str, head_ref: str, repository_id: str) -> dict:
    repo = repo.resolve()
    if not repo.is_dir():
        raise ValueError(f"仓库不存在: {repo}")
    base_commit = git(repo, "rev-parse", f"{base_ref}^{{commit}}").decode().strip()
    head_commit = git(repo, "rev-parse", f"{head_ref}^{{commit}}").decode().strip()
    revision_range = f"{base_commit}...{head_commit}"
    diff = git(repo, "diff", "--binary", revision_range, "--")
    changed_files = [
        item.decode("utf-8", errors="replace")
        for item in git(repo, "diff", "--name-only", "-z", revision_range, "--").split(b"\0")
        if item
    ]
    dirty_paths = [
        line[3:]
        for line in git(repo, "status", "--porcelain=v1", "--untracked-files=all").decode(
            "utf-8", errors="replace"
        ).splitlines()
        if len(line) > 3
    ]
    return {
        "id": repository_id,
        "path": str(repo),
        "base_ref": base_ref,
        "head_ref": head_ref,
        "base_commit": base_commit,
        "head_commit": head_commit,
        "diff_sha256": hashlib.sha256(diff).hexdigest(),
        "changed_files": changed_files,
        "dirty_worktree": bool(dirty_paths),
        "dirty_paths": dirty_paths,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", required=True)
    parser.add_argument("--base", required=True)
    parser.add_argument("--head", required=True)
    parser.add_argument("--id", required=True)
    args = parser.parse_args()
    try:
        result = capture_scope(Path(args.repo), args.base, args.head, args.id)
    except ValueError as exc:
        print(json.dumps({"status": "FAIL", "error": str(exc)}, ensure_ascii=False))
        return 1
    print(json.dumps({"status": "CAPTURED", "repository": result}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
