"""Orchestrate stage-by-stage implementation and audit-until-clean loops for staged plans.

Designed to be executed via Antigravity's `run_workflow` tool.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
from pathlib import Path
from typing import Any

DEFAULT_MAX_AUDIT_ROUNDS = 10

NOISE_DIR_NAMES = {
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".nyc_output",
    ".cache",
    ".parcel-cache",
    ".turbo",
}

NOISE_FILE_NAMES = {
    ".coverage",
    ".DS_Store",
    "Thumbs.db",
}

NOISE_SUFFIXES = (".pyc", ".pyo", ".tsbuildinfo")

STATUS_LABELS = {
    "pending": "[ ] Pending",
    "in_progress": "[~] In Progress",
    "done": "[x] Done",
}

_STATUS_MARKER_RE = re.compile(
    r"\[\s?[xX~ ]\s?\](?:\s*(?:Pending|In Progress|Done))?"
)


def is_ignored_cache_path(rel_path: str) -> bool:
    """Return True if a relative path belongs to transient cache/build noise."""
    normalized = rel_path.replace("\\", "/").strip("/")
    if not normalized:
        return False
    parts = [part for part in normalized.split("/") if part]
    if any(part in NOISE_DIR_NAMES for part in parts):
        return True
    basename = parts[-1]
    if basename in NOISE_FILE_NAMES or basename.startswith(".coverage."):
        return True
    return normalized.lower().endswith(NOISE_SUFFIXES)


def strip_goal_prefix(prompt_text: str) -> str:
    """Strip leading whitespace and any leading `/goal` slash command prefix."""
    return re.sub(
        r"^\s*/goal(?:\s+|$)", "", prompt_text, count=1, flags=re.IGNORECASE
    ).strip()


def normalize_status(raw: str) -> str:
    """Normalize a Stage Tracker status string to 'pending', 'in_progress', or 'done'."""
    text = (raw or "").strip().lower()
    if "[x]" in text or text in {"done", "complete", "completed"}:
        return "done"
    if "[~]" in text or "in progress" in text or text == "in_progress":
        return "in_progress"
    return "pending"


def is_staged_plan_text(text: str) -> bool:
    """Return True if markdown begins with `[STAGED PLAN]` or contains `## Stage Tracker`."""
    for line in text.splitlines():
        stripped = line.strip()
        if stripped:
            if stripped.upper().startswith("[STAGED PLAN]"):
                return True
            break
    return "## stage tracker" in text.lower()


def resolve_plan_path(raw_plan_path: str | None, cwd: Path) -> Path:
    """Resolve the staged plan markdown path from args or `<cwd>/docs/*.md`."""
    if raw_plan_path and str(raw_plan_path).strip():
        candidate = Path(str(raw_plan_path).strip())
        if not candidate.is_absolute():
            candidate = cwd / candidate
        resolved = candidate.resolve()
        if not resolved.is_file():
            raise FileNotFoundError(f"Staged plan file not found: {resolved}")
        return resolved

    docs_dir = cwd / "docs"
    if not docs_dir.is_dir():
        raise FileNotFoundError(
            f"No plan_path provided and docs/ directory not found under {cwd}"
        )

    matches: list[Path] = []
    for md_file in sorted(docs_dir.glob("*.md")):
        if md_file.name.lower().endswith(".prompts.md"):
            continue
        try:
            content = md_file.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if is_staged_plan_text(content):
            matches.append(md_file.resolve())

    if len(matches) == 1:
        return matches[0]
    if not matches:
        raise ValueError(
            f"No staged plan containing '[STAGED PLAN]' or '## Stage Tracker' found in {docs_dir}"
        )
    match_list = ", ".join(str(p) for p in matches)
    raise ValueError(
        f"Multiple staged plans found in {docs_dir}; specify plan_path explicitly: {match_list}"
    )


def git_tree_fingerprint(cwd: Path) -> dict[str, Any]:
    """Capture a per-path content+status SHA-256 snapshot of the git working tree."""
    probe = subprocess.run(
        ["git", "rev-parse", "--is-inside-work-tree"],
        cwd=str(cwd),
        capture_output=True,
    )
    if probe.returncode != 0 or probe.stdout.strip().lower() != b"true":
        return {"is_git_repo": False, "entries": {}}

    top_proc = subprocess.run(
        ["git", "rev-parse", "--show-toplevel"],
        cwd=str(cwd),
        capture_output=True,
    )
    repo_root = (
        Path(top_proc.stdout.decode("utf-8", errors="replace").strip())
        if top_proc.returncode == 0 and top_proc.stdout.strip()
        else cwd
    )

    status_proc = subprocess.run(
        ["git", "status", "--porcelain=v1", "-uall", "-z"],
        cwd=str(repo_root),
        capture_output=True,
    )
    if status_proc.returncode != 0:
        raise RuntimeError(
            f"git status failed: {status_proc.stderr.decode('utf-8', errors='replace')}"
        )

    tokens = status_proc.stdout.split(b"\x00")
    entries: dict[str, str] = {}
    idx = 0
    while idx < len(tokens):
        rec = tokens[idx]
        idx += 1
        if not rec:
            continue
        if len(rec) < 4:
            continue
        xy = rec[:2].decode("ascii", errors="replace")
        rel_path = rec[3:].decode("utf-8", errors="replace")
        if xy[0] in ("R", "C") or xy[1] in ("R", "C"):
            # Rename/copy entries emit a second NUL-delimited original path token.
            if idx < len(tokens):
                idx += 1

        if xy == "??" and is_ignored_cache_path(rel_path):
            continue

        hasher = hashlib.sha256()
        hasher.update(xy.encode("ascii", errors="replace"))
        hasher.update(b"\x00")

        disk_path = repo_root / rel_path
        if disk_path.is_symlink():
            hasher.update(b"SYMLINK:")
            hasher.update(os.readlink(disk_path).encode("utf-8", errors="replace"))
        elif disk_path.is_file():
            hasher.update(b"FILE:")
            hasher.update(disk_path.read_bytes())
        elif disk_path.is_dir():
            hasher.update(b"DIR")
        else:
            hasher.update(b"DELETED")

        if xy[0] not in (" ", "?"):
            hasher.update(b"\x00INDEX:")
            idx_proc = subprocess.run(
                ["git", "show", f":{rel_path}"],
                cwd=str(repo_root),
                capture_output=True,
            )
            if idx_proc.returncode == 0:
                hasher.update(idx_proc.stdout)
            else:
                hasher.update(b"MISSING_INDEX")

        entries[rel_path] = hasher.hexdigest()

    return {"is_git_repo": True, "entries": entries}


def diff_fingerprints(before: dict[str, Any], after: dict[str, Any]) -> list[str]:
    """Return sorted relative paths whose status or content changed between snapshots."""
    if not before.get("is_git_repo") or not after.get("is_git_repo"):
        return []
    before_entries: dict[str, str] = before.get("entries", {})
    after_entries: dict[str, str] = after.get("entries", {})
    all_paths = set(before_entries.keys()) | set(after_entries.keys())
    return sorted(
        path for path in all_paths if before_entries.get(path) != after_entries.get(path)
    )


def _first_cell_matches_stage(cell: str, stage_number: int) -> bool:
    """Return True if a Stage Tracker table's first cell refers to `stage_number`."""
    cleaned = re.sub(r"[*`_\s]+", " ", cell).strip()
    pattern = rf"^(?:stage\s+)?{stage_number}(?:$|[:\s\-–—.])"
    return re.match(pattern, cleaned, flags=re.IGNORECASE) is not None


def update_stage_tracker_status(
    plan_path: Path, stage_number: int, new_status: str
) -> bool:
    """Update Stage `stage_number`'s status inside `## Stage Tracker` only."""
    if new_status not in STATUS_LABELS:
        raise ValueError(f"Invalid status '{new_status}'; expected one of {list(STATUS_LABELS)}")

    raw_bytes = plan_path.read_bytes()
    raw_text = raw_bytes.decode("utf-8")
    newline = "\r\n" if "\r\n" in raw_text else "\n"
    lines = raw_text.splitlines()

    in_tracker = False
    updated = False
    for i, line in enumerate(lines):
        stripped = line.strip()
        if re.match(r"^##\s+Stage\s+Tracker\b", stripped, flags=re.IGNORECASE):
            in_tracker = True
            continue
        if in_tracker and re.match(r"^##\s+", stripped):
            break
        if not in_tracker or not stripped.startswith("|"):
            continue

        cells = line.split("|")
        # Pipe row format: | col1 | col2 | ... | -> cells[1:-1] are data columns
        if len(cells) < 4:
            continue
        first_cell = cells[1].strip()
        if not first_cell or set(first_cell) <= {"-", ":"}:
            continue
        if not _first_cell_matches_stage(first_cell, stage_number):
            continue

        label = STATUS_LABELS[new_status]
        if _STATUS_MARKER_RE.search(line):
            lines[i] = _STATUS_MARKER_RE.sub(label, line, count=1)
        else:
            # Replace the last non-empty pipe cell in the row.
            target_idx = None
            for col_idx in range(len(cells) - 1, 0, -1):
                if cells[col_idx].strip() or col_idx == len(cells) - 2:
                    if col_idx == len(cells) - 1 and not cells[col_idx].strip():
                        continue
                    target_idx = col_idx
                    break
            if target_idx is None:
                return False
            cells[target_idx] = f" {label} "
            lines[i] = "|".join(cells)
        updated = True
        break

    if not updated:
        return False

    trailing = newline if raw_text.endswith(("\n", "\r\n")) else ""
    plan_path.write_bytes((newline.join(lines) + trailing).encode("utf-8"))
    return True


def validate_parsed_plan(data: dict[str, Any]) -> list[dict[str, Any]]:
    """Validate and normalize parsed stages from the plan-parser agent."""
    if not isinstance(data, dict) or not isinstance(data.get("stages"), list):
        raise ValueError("Parsed plan payload must contain a 'stages' list")
    raw_stages = data["stages"]
    if not raw_stages:
        raise ValueError("Parsed plan contains zero stages")

    seen_numbers: set[int] = set()
    normalized: list[dict[str, Any]] = []
    for item in raw_stages:
        if not isinstance(item, dict):
            raise ValueError(f"Invalid stage entry (expected object): {item!r}")
        stage_num = item.get("stage_number")
        if isinstance(stage_num, bool) or not isinstance(stage_num, int) or stage_num < 1:
            raise ValueError(f"Invalid stage_number: {stage_num!r}")
        if stage_num in seen_numbers:
            raise ValueError(f"Duplicate stage_number found in parsed plan: {stage_num}")
        seen_numbers.add(stage_num)

        title = str(item.get("title") or "").strip()
        if not title:
            raise ValueError(f"Stage {stage_num} is missing a non-empty title")

        raw_items = item.get("in_scope_items")
        if not isinstance(raw_items, list):
            raise ValueError(f"Stage {stage_num} in_scope_items must be a list")
        in_scope_items = [str(x).strip() for x in raw_items if str(x).strip()]

        goal_prompt = strip_goal_prefix(str(item.get("goal_prompt") or ""))
        if not goal_prompt:
            raise ValueError(f"Stage {stage_num} is missing a non-empty goal_prompt")

        normalized.append(
            {
                "stage_number": stage_num,
                "title": title,
                "in_scope_items": in_scope_items,
                "verification_gate": str(item.get("verification_gate") or "").strip(),
                "status": normalize_status(str(item.get("status") or "pending")),
                "goal_prompt": goal_prompt,
            }
        )

    normalized.sort(key=lambda s: s["stage_number"])
    return normalized


def build_implementer_prompt(
    plan_path: Path,
    stage: dict[str, Any],
    future_items: list[str],
) -> str:
    """Build the goal-execution prompt for a single stage's Implementer agent."""
    stage_num = stage["stage_number"]
    in_scope_str = ", ".join(stage["in_scope_items"]) or "(see stage prompt)"
    future_str = ", ".join(future_items) if future_items else "None (this is the final stage)"
    gate_str = stage["verification_gate"] or "Run all relevant build, type-check, lint, and test commands."

    return (
        f"Execute Stage {stage_num}: {stage['title']}\n\n"
        f"You are executing **Stage {stage_num}** of the staged plan at `{plan_path}` "
        "under strict goal-completion mode.\n\n"
        "### Scope & Boundaries\n"
        f"- **In-Scope Items (Stage {stage_num}):** {in_scope_str}\n"
        f"- **Out-of-Scope Future Items (Stages {stage_num + 1}+):** {future_str}\n"
        f"- **Expected Verification Gate:** {gate_str}\n\n"
        "### Mandatory Rules\n"
        "1. Fully implement every in-scope item for this stage cleanly with zero shortcuts or unintended mocks.\n"
        "2. Do NOT implement out-of-scope future stages yet. If a future stage requires a temporary compile-time placeholder, "
        "annotate it directly above with `// STUB(Stage X / <Item>): <what needs to be built>`.\n"
        "3. Do **NOT** edit `## Stage Tracker` in the plan file; the orchestrator updates stage statuses exclusively.\n"
        "4. Run every relevant build, type-check, lint, and test command and confirm all pass before calling `finish`.\n"
        "5. Only set `completed: false` and populate `blockers` if you hit a hard external blocker (missing credentials, unreachable service, or missing tool/dependency you cannot resolve).\n\n"
        "### Stage Prompt\n"
        f"{stage['goal_prompt']}\n"
    )


def build_audit_prompt(
    plan_path: Path,
    stage: dict[str, Any],
    cumulative_in_scope: list[str],
    future_items: list[str],
    is_final_stage: bool,
    round_num: int,
    max_rounds: int,
    prev_audit_context: str = "",
) -> str:
    """Build a fresh `plan-audit` subagent prompt scoped strictly to Stages 1..k."""
    plan_audit_skill = (
        Path.home() / ".gemini" / "config" / "skills" / "plan-audit" / "SKILL.md"
    )
    stage_num = stage["stage_number"]
    in_scope_str = ", ".join(cumulative_in_scope) or "(see plan Stages 1..k)"
    future_str = ", ".join(future_items) if future_items else "None (final stage)"
    final_rule = (
        "This IS the **final stage** of the plan: Out-of-Scope is empty, and **ZERO** `STUB(...)` placeholders or temporary stubs may remain anywhere in the codebase."
        if is_final_stage
        else "Preserve valid `STUB(Stage X / ...)` or `STUB(Phase X)` placeholders belonging strictly to Out-of-Scope future stages, provided they compile/type-check cleanly."
    )
    prev_section = (
        f"\n### Previous Audit Round Context\n{prev_audit_context}\n"
        if prev_audit_context
        else ""
    )

    return (
        f"Audit Stage 1..{stage_num} (Round {round_num}/{max_rounds})\n\n"
        f"First, read `{plan_audit_skill}` and follow its instructions in **Automated / Subagent Mode**.\n"
        f"Then read the staged plan at `{plan_path}`.\n\n"
        "### Cumulative Audit Boundary\n"
        f"- **Target Stage Boundary:** `Stages 1 through {stage_num}`\n"
        f"- **In-Scope Items (must be 100% production-ready, wired, and verified):** {in_scope_str}\n"
        f"- **Out-of-Scope Future Items (do NOT implement):** {future_str}\n"
        f"- **Stub Policy:** {final_rule}\n"
        f"{prev_section}\n"
        "### Critical Audit Rules\n"
        "1. Compare every requirement in `Stages 1 through "
        f"{stage_num}` against the codebase; hunt down gaps, missing edge cases, dead/unwired code, and unintended mocks.\n"
        "2. Fix every real gap/defect/unintended mock you find within `Stages 1 through "
        f"{stage_num}` and re-run all build, type-check, lint, and test commands until passing.\n"
        "3. **Zero-Diff Clean Pass Rule:** If everything in `Stages 1 through "
        f"{stage_num}` already passes with zero gaps and zero unintended mocks, make **ZERO file edits** "
        "(no formatting tweaks, cosmetic refactors, or comment churn) and report `fixes_made: 0`, `passed: true`, `verification_passed: true`, and `remaining_gaps: []`.\n"
        "4. Do **NOT** edit `## Stage Tracker` in the plan file and do **NOT** pause to ask the user.\n"
    )


def extract_child_transcript_path(error_text: str) -> Path | None:
    """Extract a failed child agent's transcript.jsonl path from a WorkflowError message."""
    match = re.search(r'agent\s+"([0-9a-fA-F-]+)"', error_text or "")
    if not match:
        return None
    cid = match.group(1)
    return (
        Path.home()
        / ".gemini"
        / "antigravity"
        / "brain"
        / cid
        / ".system_generated"
        / "logs"
        / "transcript.jsonl"
    )


def _split_top_level_items(raw_items: str) -> list[str]:
    """Split comma-separated items while keeping commas inside parentheses intact."""
    items: list[str] = []
    buf: list[str] = []
    depth = 0
    for ch in raw_items:
        if ch == "(":
            depth += 1
            buf.append(ch)
        elif ch == ")":
            depth = max(0, depth - 1)
            buf.append(ch)
        elif ch == "," and depth == 0:
            part = "".join(buf).strip()
            if part:
                items.append(part)
            buf = []
        else:
            buf.append(ch)
    tail = "".join(buf).strip()
    if tail:
        items.append(tail)
    return items


def _derive_stage_title(
    stage_num: int, heading_rest: str, goal_prompt: str, in_scope_items: list[str]
) -> str:
    """Derive a concise human-readable title for a stage from its prompt or heading."""
    first_line = goal_prompt.splitlines()[0].strip() if goal_prompt else ""
    paren_match = re.search(
        rf"\bStage\s+{stage_num}\s*\(([^)]+)\)", first_line, flags=re.IGNORECASE
    )
    if paren_match:
        candidate = paren_match.group(1).strip()
        if candidate:
            return candidate

    cleaned_heading = re.sub(
        r"^[—–\-:\s]+", "", heading_rest or ""
    ).strip()
    cleaned_heading = re.sub(
        r"^Switch\s+model\s+to\s*:.*$", "", cleaned_heading, flags=re.IGNORECASE
    ).strip()
    if cleaned_heading:
        return cleaned_heading

    if in_scope_items:
        return ", ".join(in_scope_items)
    return f"Stage {stage_num}"


def resolve_sibling_prompts_path(plan_path: Path) -> Path:
    """Return the expected sibling `.prompts.md` path for a staged plan."""
    return plan_path.with_name(f"{plan_path.stem}.prompts.md")


def _parse_stage_prompts(
    text: str, *, require_section_header: bool
) -> dict[int, tuple[str, str]]:
    """Extract fenced `/goal` prompts keyed by stage number from markdown text."""
    stage_prompts: dict[int, tuple[str, str]] = {}
    in_prompts = not require_section_header
    current_stage: int | None = None
    current_heading_rest = ""
    in_fence = False
    fence_char = ""
    fence_len = 0
    fence_lines: list[str] = []

    for line in text.splitlines():
        stripped = line.strip()
        if not in_prompts:
            if re.match(r"^##\s+Stage\b.*Prompt", stripped, flags=re.IGNORECASE):
                in_prompts = True
            continue

        if in_fence:
            close_match = re.match(
                rf"^({re.escape(fence_char)}{{{fence_len},}})\s*$", stripped
            )
            if close_match:
                if current_stage is not None and current_stage not in stage_prompts:
                    prompt_body = strip_goal_prefix("\n".join(fence_lines))
                    if prompt_body:
                        stage_prompts[current_stage] = (
                            current_heading_rest,
                            prompt_body,
                        )
                in_fence = False
                fence_char = ""
                fence_len = 0
                fence_lines = []
                current_stage = None
            else:
                fence_lines.append(line)
            continue

        if require_section_header and (
            re.match(r"^---\s*$", stripped) or re.match(r"^##\s+", stripped)
        ):
            break

        heading_pattern = (
            r"^###\s+(?:Prompt\s+\d+\s*[—–\-:]\s*)?Stage\s+(\d+)\b(.*)$"
            if require_section_header
            else r"^#{2,3}\s+(?:Prompt\s+\d+\s*[—–\-:]\s*)?Stage\s+(\d+)\b(.*)$"
        )
        sub_match = re.match(heading_pattern, stripped, flags=re.IGNORECASE)
        if sub_match:
            current_stage = int(sub_match.group(1))
            current_heading_rest = sub_match.group(2).strip()
            continue

        if not require_section_header and re.match(r"^##\s+", stripped):
            if not re.match(r"^##\s+Stage\b.*Prompt", stripped, flags=re.IGNORECASE):
                current_stage = None
                current_heading_rest = ""
            continue

        fence_match = re.match(r"^(`{3,}|~{3,})(.*)$", stripped)
        if fence_match and current_stage is not None:
            in_fence = True
            fence_str = fence_match.group(1)
            fence_char = fence_str[0]
            fence_len = len(fence_str)
            fence_lines = []

    return stage_prompts


def _synthesize_stage_goal_prompt(
    plan_path: Path, stage_num: int, meta: dict[str, Any]
) -> str:
    """Synthesize a fallback stage prompt from `## Stage Tracker` metadata."""
    items = meta.get("in_scope_items") or []
    items_str = ", ".join(items) if items else f"Stage {stage_num} items"
    gate = (meta.get("verification_gate") or "").strip()
    gate_clause = (
        f" Verify completion against gate: {gate}."
        if gate
        else " Run all relevant build, type-check, lint, and test checks."
    )
    return (
        f"Implement Stage {stage_num} ({items_str}) according to `{plan_path}`."
        f"{gate_clause}"
    )


def parse_staged_plan_markdown(plan_path: Path) -> dict[str, Any] | None:
    """Deterministically parse a `plan-stage` markdown document into structured stages.

    Reads `## Stage Tracker` from `plan_path` and resolves stage `/goal` prompts
    from the sibling `<stem>.prompts.md` file first, then legacy inline
    `## Stage ... Prompts` inside `plan_path`, synthesizing from tracker rows if
    neither provides a prompt block. Returns `None` only if `plan_path` lacks a
    parseable `## Stage Tracker` table so the caller can fall back to an LLM parser.
    """
    text = plan_path.read_text(encoding="utf-8", errors="replace")
    lines = text.splitlines()

    plan_title = plan_path.stem
    for line in lines:
        h1_match = re.match(r"^#\s+(.+)$", line.strip())
        if h1_match:
            plan_title = h1_match.group(1).strip()
            break

    # 1. Parse the first markdown table inside `## Stage Tracker`.
    tracker_rows: dict[int, dict[str, Any]] = {}
    in_tracker = False
    table_started = False
    col_map: dict[str, int] | None = None

    for line in lines:
        stripped = line.strip()
        if not in_tracker:
            if re.match(r"^##\s+Stage\s+Tracker\b", stripped, flags=re.IGNORECASE):
                in_tracker = True
            continue

        if re.match(r"^#{2,3}\s+", stripped):
            break
        if not stripped.startswith("|"):
            if table_started:
                break
            continue

        raw_cells = [c.strip() for c in line.split("|")[1:-1]]
        if not raw_cells:
            continue
        if all(c and set(c) <= {"-", ":"} for c in raw_cells):
            continue

        if col_map is None:
            lowered = [c.lower() for c in raw_cells]
            stage_idx = next(
                (idx for idx, h in enumerate(lowered) if "stage" in h), 0
            )
            items_idx = next(
                (
                    idx
                    for idx, h in enumerate(lowered)
                    if "item" in h or "covered" in h
                ),
                1 if len(lowered) > 1 else 0,
            )
            gate_idx = next(
                (
                    idx
                    for idx, h in enumerate(lowered)
                    if "gate" in h or "verification" in h
                ),
                -1,
            )
            status_idx = next(
                (idx for idx, h in enumerate(lowered) if "status" in h),
                len(lowered) - 1,
            )
            col_map = {
                "stage": stage_idx,
                "items": items_idx,
                "gate": gate_idx,
                "status": status_idx,
            }
            table_started = True
            continue

        stage_cell = (
            raw_cells[col_map["stage"]]
            if col_map["stage"] < len(raw_cells)
            else ""
        )
        cleaned_stage = re.sub(r"[*`_\s]+", " ", stage_cell).strip()
        num_match = re.match(
            r"^(?:stage\s+)?(\d+)(?:$|[:\s\-–—.])",
            cleaned_stage,
            flags=re.IGNORECASE,
        )
        if not num_match:
            continue
        stage_num = int(num_match.group(1))

        items_cell = (
            raw_cells[col_map["items"]]
            if col_map["items"] < len(raw_cells)
            else ""
        )
        gate_cell = (
            raw_cells[col_map["gate"]]
            if 0 <= col_map["gate"] < len(raw_cells)
            else ""
        )
        status_cell = (
            raw_cells[col_map["status"]]
            if col_map["status"] < len(raw_cells)
            else "pending"
        )
        tracker_rows[stage_num] = {
            "in_scope_items": _split_top_level_items(items_cell),
            "verification_gate": gate_cell,
            "status": normalize_status(status_cell.strip("` ")),
        }

    if not tracker_rows:
        return None

    # 2. Resolve prompts from sibling `.prompts.md`, legacy inline section, or tracker synthesis.
    stage_prompts: dict[int, tuple[str, str]] = {}
    prompts_path = resolve_sibling_prompts_path(plan_path)
    if prompts_path.is_file():
        prompts_text = prompts_path.read_text(encoding="utf-8", errors="replace")
        stage_prompts.update(
            _parse_stage_prompts(prompts_text, require_section_header=False)
        )

    if not all(stage_num in stage_prompts for stage_num in tracker_rows):
        inline_prompts = _parse_stage_prompts(text, require_section_header=True)
        for stage_num, value in inline_prompts.items():
            stage_prompts.setdefault(stage_num, value)

    raw_stages: list[dict[str, Any]] = []
    for stage_num in sorted(tracker_rows):
        meta = tracker_rows[stage_num]
        if stage_num in stage_prompts:
            heading_rest, goal_prompt = stage_prompts[stage_num]
        else:
            heading_rest = ""
            goal_prompt = _synthesize_stage_goal_prompt(plan_path, stage_num, meta)
        title = _derive_stage_title(
            stage_num, heading_rest, goal_prompt, meta["in_scope_items"]
        )
        raw_stages.append(
            {
                "stage_number": stage_num,
                "title": title,
                "in_scope_items": meta["in_scope_items"],
                "verification_gate": meta["verification_gate"],
                "status": meta["status"],
                "goal_prompt": goal_prompt,
            }
        )

    validated = validate_parsed_plan(
        {"plan_title": plan_title, "stages": raw_stages}
    )
    return {"plan_title": plan_title, "stages": validated}


def run_git_commit(cwd: Path, stage_number: int, stage_title: str) -> tuple[bool, str]:
    """Stage all changes and create a local git commit for a verified stage."""
    add_proc = subprocess.run(
        ["git", "add", "-A"],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if add_proc.returncode != 0:
        return False, f"git add -A failed: {add_proc.stderr.strip()}"

    diff_proc = subprocess.run(
        ["git", "diff", "--cached", "--quiet"],
        cwd=str(cwd),
        capture_output=True,
    )
    if diff_proc.returncode == 0:
        return True, "No staged changes to commit."

    msg = f"feat(stage-{stage_number}): {stage_title} [verified]"
    commit_proc = subprocess.run(
        ["git", "commit", "-m", msg],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if commit_proc.returncode != 0:
        return False, f"git commit failed: {commit_proc.stderr.strip()}"
    return True, msg


# === WORKFLOW ENTRYPOINT ===

PARSE_SCHEMA = {
    "type": "object",
    "properties": {
        "plan_title": {"type": "string"},
        "stages": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "stage_number": {"type": "integer"},
                    "title": {"type": "string"},
                    "in_scope_items": {
                        "type": "array",
                        "items": {"type": "string"},
                    },
                    "verification_gate": {"type": "string"},
                    "status": {
                        "type": "string",
                        "enum": ["pending", "in_progress", "done"],
                    },
                    "goal_prompt": {"type": "string"},
                },
                "required": [
                    "stage_number",
                    "title",
                    "in_scope_items",
                    "verification_gate",
                    "status",
                    "goal_prompt",
                ],
            },
        },
    },
    "required": ["plan_title", "stages"],
}

IMPLEMENTER_SCHEMA = {
    "type": "object",
    "properties": {
        "completed": {"type": "boolean"},
        "summary": {"type": "string"},
        "files_changed": {"type": "array", "items": {"type": "string"}},
        "verification_commands_run": {
            "type": "array",
            "items": {"type": "string"},
        },
        "verification_passed": {"type": "boolean"},
        "blockers": {"type": "array", "items": {"type": "string"}},
    },
    "required": [
        "completed",
        "summary",
        "files_changed",
        "verification_commands_run",
        "verification_passed",
        "blockers",
    ],
}

AUDIT_SCHEMA = {
    "type": "object",
    "properties": {
        "passed": {"type": "boolean"},
        "fixes_made": {"type": "integer"},
        "fixes_summary": {"type": "array", "items": {"type": "string"}},
        "remaining_gaps": {"type": "array", "items": {"type": "string"}},
        "preserved_stubs": {"type": "array", "items": {"type": "string"}},
        "verification_commands_run": {
            "type": "array",
            "items": {"type": "string"},
        },
        "verification_passed": {"type": "boolean"},
    },
    "required": [
        "passed",
        "fixes_made",
        "fixes_summary",
        "remaining_gaps",
        "preserved_stubs",
        "verification_commands_run",
        "verification_passed",
    ],
}


async def run_workflow_agent(
    prompt: str,
    schema: dict[str, Any],
    *,
    role: str,
    agent_type: str = "self",
    model: str = "inherit",
) -> dict[str, Any]:
    """Run a workflow agent with automatic `self+inherit` deadlock recovery and transcript diagnostics."""
    try:
        return await agent(
            prompt,
            schema=schema,
            role=role,
            type_name=agent_type,
            workspace="inherit",
            model=model,
        )
    except Exception as exc:
        err_msg = str(exc)
        if (
            "ended without calling finish" in err_msg
            and agent_type == "self"
            and model == "inherit"
        ):
            failed_transcript = extract_child_transcript_path(err_msg)
            log(
                f"Warning: {role} hit child-agent finish failure under self+inherit "
                "(possible two-phase Plan/Execute deadlock). Retrying once with model='pro'..."
                + (
                    f" Prior transcript: {failed_transcript}"
                    if failed_transcript
                    else ""
                )
            )
            try:
                return await agent(
                    prompt,
                    schema=schema,
                    role=f"{role} (pro retry)",
                    type_name="self",
                    workspace="inherit",
                    model="pro",
                )
            except Exception as retry_exc:
                retry_msg = str(retry_exc)
                retry_transcript = extract_child_transcript_path(retry_msg)
                if retry_transcript:
                    log(f"{role} retry child transcript: {retry_transcript}")
                raise RuntimeError(
                    f"{retry_msg}"
                    + (
                        f" (child transcript: {retry_transcript})"
                        if retry_transcript
                        else ""
                    )
                ) from retry_exc

        if "ended without calling finish" in err_msg:
            child_transcript = extract_child_transcript_path(err_msg)
            if child_transcript:
                log(f"{role} child transcript: {child_transcript}")
                raise RuntimeError(
                    f"{err_msg} (child transcript: {child_transcript})"
                ) from exc
        raise


async def run_plan_workflow() -> None:
    """Parse the staged plan and execute implement + audit-until-clean per stage."""
    cfg = args if isinstance(args, dict) else {}
    cwd = Path(WORKSPACES[0]) if WORKSPACES else Path.cwd()
    plan_path = resolve_plan_path(cfg.get("plan_path"), cwd)

    start_stage = cfg.get("start_stage")
    end_stage = cfg.get("end_stage")
    raw_cap = cfg.get("max_audit_rounds")
    max_audit_rounds = (
        int(raw_cap) if raw_cap is not None else DEFAULT_MAX_AUDIT_ROUNDS
    )
    if max_audit_rounds < 1:
        raise ValueError(f"max_audit_rounds must be >= 1, got {max_audit_rounds}")
    auto_commit = bool(cfg.get("auto_commit", False))
    agent_type = str(cfg.get("agent_type") or "self").strip() or "self"
    model_tier = str(cfg.get("model") or "inherit").strip() or "inherit"

    phase("Parse Staged Plan")
    log(f"Parsing staged plan: {plan_path}")
    parsed_local = parse_staged_plan_markdown(plan_path)
    if parsed_local is not None:
        stages = parsed_local["stages"]
        log(f"Parsed {len(stages)} stage(s) deterministically in Python (0 LLM tokens).")
    else:
        log("Standard markdown parser returned None; falling back to parser agent.")
        sibling_prompts = resolve_sibling_prompts_path(plan_path)
        prompts_hint = (
            f" and sibling prompts file `{sibling_prompts}`"
            if sibling_prompts.is_file()
            else ""
        )
        parse_prompt = (
            f"Parse Staged Plan: {plan_path.name}\n\n"
            f"Read `{plan_path}`{prompts_hint} completely and extract:\n"
            "- `plan_title`: the document's main title\n"
            "- `stages`: an ordered list of every Stage in `## Stage Tracker` and any `/goal` prompts "
            "(from the sibling `.prompts.md` file or inline `## Stage /goal Prompts`, or synthesized from the stage items if none exist), "
            "including exact integer `stage_number`, `title`, `in_scope_items` (list of exact plan items covered), "
            "`verification_gate`, normalized `status` (`pending`, `in_progress`, or `done`), and the verbatim "
            "stage `/goal` prompt text as `goal_prompt` (you may keep or strip leading `/goal `).\n"
            "Do NOT modify any files."
        )
        parsed = await run_workflow_agent(
            parse_prompt,
            PARSE_SCHEMA,
            role="Parse Staged Plan",
            agent_type=agent_type,
            model=model_tier,
        )
        stages = validate_parsed_plan(parsed)
    log(f"Discovered {len(stages)} stage(s) in {plan_path.name}")

    stages_completed: list[int] = []
    stages_skipped: list[int] = []
    stage_details: list[dict[str, Any]] = []

    max_stage_num = stages[-1]["stage_number"]

    for idx, stage in enumerate(stages):
        k = stage["stage_number"]
        title = stage["title"]

        if start_stage is not None and k < int(start_stage):
            stages_skipped.append(k)
            stage_details.append(
                {
                    "stage": k,
                    "title": title,
                    "status": "skipped_range",
                    "audit_rounds": 0,
                    "verification_gate": stage["verification_gate"],
                }
            )
            continue
        if end_stage is not None and k > int(end_stage):
            stages_skipped.append(k)
            stage_details.append(
                {
                    "stage": k,
                    "title": title,
                    "status": "skipped_range",
                    "audit_rounds": 0,
                    "verification_gate": stage["verification_gate"],
                }
            )
            continue
        if stage["status"] == "done":
            log(f"Skipping Stage {k} ({title}): already marked [x] Done")
            stages_skipped.append(k)
            stage_details.append(
                {
                    "stage": k,
                    "title": title,
                    "status": "already_done",
                    "audit_rounds": 0,
                    "verification_gate": stage["verification_gate"],
                }
            )
            continue

        phase(f"Stage {k}: {title}")
        if not update_stage_tracker_status(plan_path, k, "in_progress"):
            log(f"Warning: could not update Stage {k} row in Stage Tracker to [~] In Progress")

        cumulative_in_scope: list[str] = []
        for prev_stage in stages[: idx + 1]:
            cumulative_in_scope.extend(prev_stage["in_scope_items"])
        future_items: list[str] = []
        for next_stage in stages[idx + 1 :]:
            future_items.extend(next_stage["in_scope_items"])

        impl_prompt = build_implementer_prompt(plan_path, stage, future_items)
        log(f"Running Stage {k} Implementer...")
        impl_res = await run_workflow_agent(
            impl_prompt,
            IMPLEMENTER_SCHEMA,
            role=f"Stage {k} Implementer",
            agent_type=agent_type,
            model=model_tier,
        )
        log(
            f"Stage {k} Implementer finished: completed={impl_res['completed']}, "
            f"verification_passed={impl_res['verification_passed']}, "
            f"files_changed={len(impl_res['files_changed'])}"
        )

        if not impl_res["completed"] and impl_res["blockers"]:
            halt_payload = {
                "halted_at_stage": k,
                "reason": "implementer_blocked",
                "blockers": impl_res["blockers"],
                "summary": impl_res["summary"],
            }
            print(json.dumps(halt_payload, indent=2))
            raise RuntimeError(
                f"Stage {k} halted on implementer blockers: {impl_res['blockers']}"
            )

        clean_passed = False
        rounds_used = 0
        prev_audit_context = ""
        last_audit_res: dict[str, Any] = {}
        last_touched_files: list[str] = []

        for round_num in range(1, max_audit_rounds + 1):
            rounds_used = round_num
            before_fp = git_tree_fingerprint(cwd)
            audit_prompt = build_audit_prompt(
                plan_path=plan_path,
                stage=stage,
                cumulative_in_scope=cumulative_in_scope,
                future_items=future_items,
                is_final_stage=(k == max_stage_num),
                round_num=round_num,
                max_rounds=max_audit_rounds,
                prev_audit_context=prev_audit_context,
            )
            log(f"Stage {k} Audit round {round_num}/{max_audit_rounds}...")
            audit_res = await run_workflow_agent(
                audit_prompt,
                AUDIT_SCHEMA,
                role=f"Stage {k} Audit #{round_num}",
                agent_type=agent_type,
                model=model_tier,
            )
            after_fp = git_tree_fingerprint(cwd)
            touched_files = diff_fingerprints(before_fp, after_fp)

            last_audit_res = audit_res
            last_touched_files = touched_files

            is_clean = (
                audit_res["passed"] is True
                and audit_res["verification_passed"] is True
                and int(audit_res["fixes_made"]) == 0
                and len(audit_res["remaining_gaps"]) == 0
                and len(touched_files) == 0
            )
            if is_clean:
                log(
                    f"Stage {k} Audit #{round_num} CLEAN PASS "
                    "(passed=True, fixes_made=0, remaining_gaps=[], files_touched=0)."
                )
                clean_passed = True
                break

            log(
                f"Stage {k} Audit #{round_num} not clean: "
                f"passed={audit_res['passed']}, "
                f"verification_passed={audit_res['verification_passed']}, "
                f"fixes_made={audit_res['fixes_made']}, "
                f"remaining_gaps={audit_res['remaining_gaps']}, "
                f"files_touched={touched_files}"
            )
            prev_audit_context = (
                f"Prior round #{round_num} was not clean:\n"
                f"- fixes_made: {audit_res['fixes_made']} ({audit_res['fixes_summary']})\n"
                f"- remaining_gaps: {audit_res['remaining_gaps']}\n"
                f"- verification_passed: {audit_res['verification_passed']}\n"
                f"- files_modified_during_audit: {touched_files}\n"
                "Re-verify everything from scratch for Stages 1.."
                f"{k} and fix any remaining issues."
            )

        if not clean_passed:
            halt_payload = {
                "halted_at_stage": k,
                "reason": "max_audit_rounds_exhausted",
                "max_audit_rounds": max_audit_rounds,
                "last_audit": last_audit_res,
                "last_touched_files": last_touched_files,
            }
            print(json.dumps(halt_payload, indent=2))
            raise RuntimeError(
                f"Stage {k} failed to achieve a clean zero-fix audit within "
                f"{max_audit_rounds} rounds."
            )

        if not update_stage_tracker_status(plan_path, k, "done"):
            log(f"Warning: could not update Stage {k} row in Stage Tracker to [x] Done")

        if auto_commit:
            ok_commit, commit_msg = run_git_commit(cwd, k, title)
            log(f"Auto-commit Stage {k}: ok={ok_commit} ({commit_msg})")
            if not ok_commit:
                raise RuntimeError(commit_msg)

        stages_completed.append(k)
        stage_details.append(
            {
                "stage": k,
                "title": title,
                "status": "done",
                "audit_rounds": rounds_used,
                "verification_gate": stage["verification_gate"],
            }
        )

    phase("Complete")
    summary = {
        "plan_path": str(plan_path),
        "stages_completed": stages_completed,
        "stages_skipped": stages_skipped,
        "details": stage_details,
    }
    log(
        f"Plan execution complete: {len(stages_completed)} stage(s) completed, "
        f"{len(stages_skipped)} stage(s) skipped."
    )
    print(json.dumps(summary, indent=2))


await run_plan_workflow()
