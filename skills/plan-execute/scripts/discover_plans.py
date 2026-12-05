"""Discover and inspect staged or unstaged implementation plans across docs/, brain/, or custom folders."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any

GENERIC_DIR_NAMES = {"users", "workspace", "scratch", "home", "temp", "tmp"}
NON_PLAN_BRAIN_NAMES = {"task.md", "walkthrough.md"}

_STAGE_TRACKER_RE = re.compile(r"^##\s+Stage\s+Tracker\b", re.MULTILINE | re.IGNORECASE)
_PLAN_CONTENT_RE = re.compile(
    r"(?:^#\s+.*plan\b|implementation\s+plan|^##\s+(?:phase|stage)\s+\d)",
    re.MULTILINE | re.IGNORECASE,
)
_H1_RE = re.compile(r"^#\s+(.+)$", re.MULTILINE)


def get_created_timestamp(path: Path) -> float:
    """Return file creation timestamp (birthtime/Windows ctime, falling back to mtime)."""
    st = path.stat()
    birth = getattr(st, "st_birthtime", None)
    if birth is not None:
        return float(birth)
    if os.name == "nt":
        return float(st.st_ctime)
    return float(st.st_mtime)


def format_created_at(ts: float) -> str:
    """Format a POSIX timestamp as local YYYY-MM-DD HH:MM."""
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M")


def is_staged_plan(text: str) -> bool:
    """Return True if the markdown begins with `[STAGED PLAN]` or contains `## Stage Tracker`."""
    for line in text.splitlines():
        stripped = line.strip()
        if stripped:
            if stripped.upper().startswith("[STAGED PLAN]"):
                return True
            break
    return _STAGE_TRACKER_RE.search(text) is not None


def is_plan_like_file(path: Path, text: str, *, is_brain: bool = False) -> bool:
    """Return True if a markdown file looks like an implementation or staged plan."""
    name_lower = path.name.lower()
    if name_lower.endswith(".prompts.md"):
        return False
    if is_staged_plan(text):
        return True
    if is_brain and name_lower in NON_PLAN_BRAIN_NAMES:
        return False
    if "plan" in name_lower or "staged_plan" in name_lower:
        return True
    return _PLAN_CONTENT_RE.search(text) is not None


def extract_plan_title(path: Path, text: str) -> str:
    """Extract the first H1 heading from markdown text, falling back to file stem."""
    match = _H1_RE.search(text)
    if match:
        title = match.group(1).strip()
        if title:
            return title
    return path.stem


def build_plan_record(path: Path, *, scope_tag: str | None = None) -> dict[str, Any]:
    """Read a plan file and construct its normalized discovery metadata record."""
    resolved = path.resolve()
    text = resolved.read_text(encoding="utf-8", errors="replace")
    ts = get_created_timestamp(resolved)
    return {
        "path": str(resolved),
        "filename": resolved.name,
        "title": extract_plan_title(resolved, text),
        "created_at": format_created_at(ts),
        "created_timestamp": ts,
        "is_staged": is_staged_plan(text),
        "scope_tag": scope_tag,
    }


def _sort_records(records: list[dict[str, Any]], limit: int) -> list[dict[str, Any]]:
    """Sort plan records newest-created first (tie-breaking by filename) and cap at limit."""
    sorted_records = sorted(
        records,
        key=lambda r: (-float(r["created_timestamp"]), r["filename"].lower()),
    )
    return sorted_records[:limit]


def discover_folder_plans(
    folder: Path, limit: int = 5, *, scope_tag: str | None = None
) -> list[dict[str, Any]]:
    """Discover up to `limit` newest plans at depth 1 in `folder`, falling back to all `.md`."""
    if not folder.is_dir():
        return []

    md_files = [
        p
        for p in folder.iterdir()
        if p.is_file()
        and p.suffix.lower() == ".md"
        and not p.name.lower().endswith(".prompts.md")
    ]
    if not md_files:
        return []

    plan_like: list[dict[str, Any]] = []
    all_md: list[dict[str, Any]] = []

    for md_path in md_files:
        try:
            text = md_path.read_text(encoding="utf-8", errors="replace")
            record = build_plan_record(md_path, scope_tag=scope_tag)
        except OSError:
            continue
        all_md.append(record)
        if is_plan_like_file(md_path, text, is_brain=False):
            plan_like.append(record)

    chosen = plan_like if plan_like else all_md
    return _sort_records(chosen, limit)


def fetch_project_conversation_ids(
    project_id: str, ls_address: str, csrf_token: str
) -> list[str]:
    """Query Antigravity ConversationService for active conversation IDs in `project_id`."""
    if not (project_id and ls_address and csrf_token):
        return []
    url = f"http://{ls_address}/product.v1.ConversationService/ListConversations"
    payload = json.dumps(
        {
            "projectId": project_id,
            "pageSize": 100,
            "includeArchived": False,
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=payload,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Connect-Protocol-Version": "1",
            "x-antigravity-csrf-token": csrf_token,
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=3) as resp:
            body = json.loads(resp.read().decode("utf-8", errors="replace"))
    except (urllib.error.URLError, OSError, TimeoutError, ValueError):
        return []

    conversations = body.get("conversations")
    if not isinstance(conversations, list):
        return []
    ids: list[str] = []
    for conv in conversations:
        if isinstance(conv, dict) and conv.get("id"):
            ids.append(str(conv["id"]))
    return ids


def _collect_brain_dir_plans(
    conv_dir: Path, *, scope_tag: str | None = None
) -> list[dict[str, Any]]:
    """Collect depth-1 plan-like `.md` records from a single brain conversation directory."""
    if not conv_dir.is_dir():
        return []
    records: list[dict[str, Any]] = []
    for entry in conv_dir.iterdir():
        if (
            not entry.is_file()
            or entry.suffix.lower() != ".md"
            or entry.name.lower().endswith(".prompts.md")
        ):
            continue
        try:
            text = entry.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if not is_plan_like_file(entry, text, is_brain=True):
            continue
        try:
            records.append(build_plan_record(entry, scope_tag=scope_tag))
        except OSError:
            continue
    return records


def _matches_workspace(plan_path: Path, cwd: Path) -> bool:
    """Return True if plan content or sibling metadata references `cwd`."""
    resolved_cwd = cwd.resolve()
    cwd_posix = resolved_cwd.as_posix().lower()
    cwd_native = str(resolved_cwd).lower()
    folder_name = resolved_cwd.name.lower()

    needles = [cwd_posix, cwd_native]
    if len(folder_name) >= 3 and folder_name not in GENERIC_DIR_NAMES:
        needles.append(folder_name)

    haystacks: list[str] = []
    try:
        haystacks.append(plan_path.read_text(encoding="utf-8", errors="replace").lower())
    except OSError:
        pass

    meta_path = plan_path.with_name(f"{plan_path.name}.metadata.json")
    if meta_path.is_file():
        try:
            haystacks.append(
                meta_path.read_text(encoding="utf-8", errors="replace").lower()
            )
        except OSError:
            pass

    combined = "\n".join(haystacks)
    return any(needle and needle in combined for needle in needles)


def discover_brain_plans(
    cwd: Path,
    brain_root: Path,
    limit: int = 3,
    project_id: str | None = None,
    ls_address: str | None = None,
    csrf_token: str | None = None,
) -> tuple[list[dict[str, Any]], str]:
    """Discover up to `limit` newest brain plans using 3-tier project scoping."""
    if not brain_root.is_dir():
        return [], "All Projects"

    pid = project_id if project_id is not None else os.environ.get("ANTIGRAVITY_PROJECT_ID", "")
    addr = ls_address if ls_address is not None else os.environ.get("ANTIGRAVITY_LS_ADDRESS", "")
    token = csrf_token if csrf_token is not None else os.environ.get("ANTIGRAVITY_CSRF_TOKEN", "")

    # Tier 1: Query ConversationService for current project's conversations.
    conv_ids = fetch_project_conversation_ids(pid, addr, token)
    if conv_ids:
        tier1_records: list[dict[str, Any]] = []
        for cid in conv_ids:
            tier1_records.extend(
                _collect_brain_dir_plans(brain_root / cid, scope_tag="Current Project")
            )
        if tier1_records:
            return _sort_records(tier1_records, limit), "Current Project"

    # Collect all depth-1 plan-like files across brain/<conv-id>/ once for Tiers 2 & 3.
    all_brain_records: list[dict[str, Any]] = []
    for conv_dir in brain_root.iterdir():
        if not conv_dir.is_dir():
            continue
        all_brain_records.extend(_collect_brain_dir_plans(conv_dir))

    if not all_brain_records:
        return [], "All Projects"

    # Tier 2: Match workspace path or project folder name in plan text or metadata.
    tier2_records: list[dict[str, Any]] = []
    for rec in all_brain_records:
        if _matches_workspace(Path(rec["path"]), cwd):
            tier2_rec = dict(rec)
            tier2_rec["scope_tag"] = "Current Project (Workspace Match)"
            tier2_records.append(tier2_rec)
    if tier2_records:
        return _sort_records(tier2_records, limit), "Current Project (Workspace Match)"

    # Tier 3: Global fallback across all brain folders.
    tier3_records: list[dict[str, Any]] = []
    for rec in all_brain_records:
        tier3_rec = dict(rec)
        tier3_rec["scope_tag"] = "All Projects"
        tier3_records.append(tier3_rec)
    return _sort_records(tier3_records, limit), "All Projects"


def _resolve_relative(raw_path: str, cwd: Path) -> Path:
    p = Path(raw_path)
    if not p.is_absolute():
        p = cwd / p
    return p.resolve()


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    parser = argparse.ArgumentParser(
        description="Discover staged or unstaged implementation plans."
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--source",
        choices=["docs", "brain", "custom"],
        help="Discovery source: docs, brain, or custom.",
    )
    mode.add_argument(
        "--inspect",
        help="Inspect a single plan file path directly.",
    )
    parser.add_argument("--cwd", default=".", help="Workspace root directory.")
    parser.add_argument("--folder", help="Target folder path when --source custom.")
    parser.add_argument(
        "--brain-root",
        default=str(Path.home() / ".gemini" / "antigravity" / "brain"),
        help="Path to Antigravity brain root directory.",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Max plans to return (default: 5 for docs/custom, 3 for brain).",
    )
    parser.add_argument(
        "--brain-limit",
        type=int,
        default=3,
        help="Max plans to return when docs falls back to brain (default: 3).",
    )

    ns = parser.parse_args(argv)
    cwd = Path(ns.cwd).resolve()
    brain_root = Path(ns.brain_root).resolve()

    if ns.inspect:
        target = _resolve_relative(ns.inspect, cwd)
        if not target.is_file():
            print(json.dumps({"exists": False, "path": str(target)}, indent=2))
            return 0
        record = build_plan_record(target)
        print(json.dumps({"exists": True, "plan": record}, indent=2))
        return 0

    if ns.source == "docs":
        limit = ns.limit if ns.limit is not None else 5
        docs_dir = cwd / "docs"
        plans = discover_folder_plans(docs_dir, limit=limit, scope_tag="docs/")
        if not docs_dir.is_dir() or not plans:
            brain_plans, scope_tag = discover_brain_plans(
                cwd, brain_root, limit=ns.brain_limit
            )
            print(
                json.dumps(
                    {
                        "requested_source": "docs",
                        "effective_source": "brain",
                        "fallback_used": "brain",
                        "scope_tag": scope_tag,
                        "plans": brain_plans,
                    },
                    indent=2,
                )
            )
            return 0
        print(
            json.dumps(
                {
                    "requested_source": "docs",
                    "effective_source": "docs",
                    "fallback_used": None,
                    "scope_tag": "docs/",
                    "plans": plans,
                },
                indent=2,
            )
        )
        return 0

    if ns.source == "brain":
        limit = ns.limit if ns.limit is not None else 3
        plans, scope_tag = discover_brain_plans(cwd, brain_root, limit=limit)
        print(
            json.dumps(
                {
                    "requested_source": "brain",
                    "effective_source": "brain",
                    "fallback_used": None,
                    "scope_tag": scope_tag,
                    "plans": plans,
                },
                indent=2,
            )
        )
        return 0

    # ns.source == "custom"
    if not ns.folder:
        parser.error("--folder is required when --source custom is specified")
    limit = ns.limit if ns.limit is not None else 5
    custom_dir = _resolve_relative(ns.folder, cwd)
    if not custom_dir.is_dir():
        print(
            json.dumps(
                {
                    "requested_source": "custom",
                    "effective_source": "custom",
                    "fallback_used": None,
                    "error": f"Folder not found: {custom_dir}",
                    "plans": [],
                },
                indent=2,
            )
        )
        return 0

    plans = discover_folder_plans(
        custom_dir, limit=limit, scope_tag=str(custom_dir)
    )
    print(
        json.dumps(
            {
                "requested_source": "custom",
                "effective_source": "custom",
                "fallback_used": None,
                "scope_tag": str(custom_dir),
                "plans": plans,
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
