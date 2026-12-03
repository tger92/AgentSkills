#!/usr/bin/env python3
"""Zero-dependency validator for the AgentSkills repository."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKILLS_DIR = ROOT / "skills"
CATALOG_PATH = ROOT / "skills-catalog.json"
README_PATH = ROOT / "README.md"

NAME_RE = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
BANNED_SUFFIXES = {".zip", ".rar", ".7z", ".tar", ".gz", ".bak", ".tmp", ".pyc", ".pyo"}
BANNED_NAMES = {".DS_Store", "Thumbs.db", "Desktop.ini", ".env"}
PRIVATE_PATH_RE = re.compile(r"(?:[A-Za-z]:\\Users\\|/Users/)")
REQUIRED_CATALOG_FIELDS = {
    "name",
    "path",
    "category",
    "summary",
    "compatibility",
    "tags",
    "added",
}


def parse_frontmatter(skill_md: Path) -> tuple[dict[str, str], list[str]]:
    """Parse minimal YAML frontmatter from SKILL.md without external dependencies."""
    errors: list[str] = []
    text = skill_md.read_text(encoding="utf-8")
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, [f"{skill_md.relative_to(ROOT)}: missing opening '---' YAML frontmatter"]

    end_idx = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            end_idx = idx
            break

    if end_idx is None:
        return {}, [f"{skill_md.relative_to(ROOT)}: missing closing '---' YAML frontmatter"]

    fields: dict[str, str] = {}
    fm_lines = lines[1:end_idx]
    i = 0
    while i < len(fm_lines):
        raw = fm_lines[i]
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            i += 1
            continue

        match = re.match(r"^([A-Za-z0-9_-]+)\s*:\s*(.*)$", raw)
        if not match:
            i += 1
            continue

        key, val = match.group(1), match.group(2).strip()
        if val in {">-", ">", "|-", "|"}:
            block_lines: list[str] = []
            i += 1
            while i < len(fm_lines):
                nxt = fm_lines[i]
                if nxt.startswith((" ", "\t")) or not nxt.strip():
                    block_lines.append(nxt.strip())
                    i += 1
                else:
                    break
            fields[key] = " ".join(part for part in block_lines if part).strip()
            continue

        if (val.startswith('"') and val.endswith('"')) or (
            val.startswith("'") and val.endswith("'")
        ):
            val = val[1:-1]
        fields[key] = val
        i += 1

    return fields, errors


def validate_skills_dir() -> tuple[set[str], list[str]]:
    """Validate every skill folder under skills/."""
    errors: list[str] = []
    found_skills: set[str] = set()

    if not SKILLS_DIR.is_dir():
        return found_skills, ["Missing required directory: skills/"]

    for entry in sorted(SKILLS_DIR.iterdir()):
        rel = entry.relative_to(ROOT)
        if not entry.is_dir():
            errors.append(f"{rel}: unexpected file directly inside skills/ (only skill directories allowed)")
            continue

        if not NAME_RE.match(entry.name):
            errors.append(f"{rel}: directory name must be lowercase hyphenated (^[a-z0-9]+(-[a-z0-9]+)*$)")

        skill_md = entry / "SKILL.md"
        if not skill_md.is_file():
            errors.append(f"{rel}: missing required SKILL.md")
            continue

        found_skills.add(entry.name)
        fields, fm_errors = parse_frontmatter(skill_md)
        errors.extend(fm_errors)

        fm_name = fields.get("name", "")
        fm_desc = fields.get("description", "")
        if not fm_name:
            errors.append(f"{skill_md.relative_to(ROOT)}: frontmatter missing 'name'")
        elif fm_name != entry.name:
            errors.append(
                f"{skill_md.relative_to(ROOT)}: frontmatter name '{fm_name}' does not match folder '{entry.name}'"
            )

        if not fm_desc:
            errors.append(f"{skill_md.relative_to(ROOT)}: frontmatter missing 'description'")

        for item in entry.rglob("*"):
            if item.is_file():
                item_rel = item.relative_to(ROOT)
                if item.name in BANNED_NAMES or item.suffix.lower() in BANNED_SUFFIXES:
                    errors.append(f"{item_rel}: banned artifact or archive file inside skill directory")
                if item.name == "SKILL.md" and item != skill_md:
                    errors.append(
                        f"{item_rel}: nested SKILL.md found (skills must be flat at skills/<name>/SKILL.md)"
                    )
                if item.suffix.lower() in {".md", ".py", ".sh", ".json", ".txt", ".yaml", ".yml"}:
                    content = item.read_text(encoding="utf-8", errors="ignore")
                    if PRIVATE_PATH_RE.search(content):
                        errors.append(
                            f"{item_rel}: contains hardcoded local user path (C:\\Users\\... or /Users/...)"
                        )

    return found_skills, errors


def validate_catalog(found_skills: set[str]) -> tuple[list[str], list[str]]:
    """Validate skills-catalog.json and ensure parity with skills/."""
    errors: list[str] = []
    catalog_names: list[str] = []

    if not CATALOG_PATH.is_file():
        return catalog_names, ["Missing required file: skills-catalog.json"]

    try:
        data = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        return catalog_names, [f"skills-catalog.json: invalid JSON ({exc})"]

    categories = data.get("categories")
    if not isinstance(categories, dict) or not categories:
        errors.append("skills-catalog.json: 'categories' must be a non-empty object")
        categories = {}

    skills = data.get("skills")
    if not isinstance(skills, list):
        return catalog_names, ["skills-catalog.json: 'skills' must be a list"]

    seen: set[str] = set()
    for idx, item in enumerate(skills):
        if not isinstance(item, dict):
            errors.append(f"skills-catalog.json: skills[{idx}] must be an object")
            continue

        missing = REQUIRED_CATALOG_FIELDS - item.keys()
        if missing:
            errors.append(f"skills-catalog.json: skills[{idx}] missing fields: {sorted(missing)}")
            continue

        name = item["name"]
        catalog_names.append(name)
        if name in seen:
            errors.append(f"skills-catalog.json: duplicate skill entry '{name}'")
        seen.add(name)

        expected_path = f"skills/{name}"
        if item["path"] != expected_path:
            errors.append(f"skills-catalog.json: '{name}' path must be '{expected_path}', got '{item['path']}'")

        if item["category"] not in categories:
            errors.append(
                f"skills-catalog.json: '{name}' category '{item['category']}' is not defined in 'categories'"
            )

        if not isinstance(item["compatibility"], list) or not item["compatibility"]:
            errors.append(f"skills-catalog.json: '{name}' compatibility must be a non-empty list")

        if not isinstance(item["tags"], list) or not item["tags"]:
            errors.append(f"skills-catalog.json: '{name}' tags must be a non-empty list")

        if not isinstance(item["added"], str) or not DATE_RE.match(item["added"]):
            errors.append(f"skills-catalog.json: '{name}' added must match YYYY-MM-DD")

    if catalog_names != sorted(catalog_names):
        errors.append("skills-catalog.json: 'skills' list must be sorted alphabetically by 'name'")

    only_in_dir = sorted(found_skills - seen)
    only_in_catalog = sorted(seen - found_skills)
    if only_in_dir:
        errors.append(f"Skills missing from skills-catalog.json: {only_in_dir}")
    if only_in_catalog:
        errors.append(f"Skills listed in skills-catalog.json without folder in skills/: {only_in_catalog}")

    return catalog_names, errors


def validate_readme(catalog_names: list[str]) -> list[str]:
    """Ensure every cataloged skill is linked in README.md."""
    errors: list[str] = []
    if not README_PATH.is_file():
        return ["Missing required file: README.md"]

    readme_text = README_PATH.read_text(encoding="utf-8")
    for name in catalog_names:
        expected_link = f"skills/{name}/SKILL.md"
        if expected_link not in readme_text:
            errors.append(f"README.md: missing link '{expected_link}' for skill '{name}'")

    return errors


def main() -> int:
    found_skills, dir_errors = validate_skills_dir()
    catalog_names, catalog_errors = validate_catalog(found_skills)
    readme_errors = validate_readme(catalog_names)

    all_errors = dir_errors + catalog_errors + readme_errors
    if all_errors:
        print("Validation failed:", file=sys.stderr)
        for err in all_errors:
            print(f"  - {err}", file=sys.stderr)
        return 1

    print(f"OK: validated {len(found_skills)} skill(s): {', '.join(sorted(found_skills))}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
