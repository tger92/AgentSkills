# AgentSkills Repository Guide

This repository (`https://github.com/tger92/AgentSkills`) is a **curated public skill library** following the open `SKILL.md` format for AI coding agents (Antigravity, Claude Code, Codex, Gemini CLI, Cursor, and `npx skills`).

## Core Rules

1. **Explicit Curation Only:** Never bulk-import or push local skills unless the user explicitly asks to publish that specific skill here.
2. **Flat `skills/` Layout:** Every skill lives directly at `skills/<skill-name>/SKILL.md`. Do **not** nest skills inside category subdirectories under `skills/`, because agent CLIs and auto-discovery expect `skills/<skill-name>/SKILL.md`. Categories and tags belong in `skills-catalog.json`.
3. **Public Safety:** Never commit secrets, API keys, tokens, private machine paths (e.g., `C:\Users\...` or `/Users/...`), or archive files (`.zip`, `.rar`, `.7z`). Store skills unpacked.
4. **Keep Catalog & README Synced:** Whenever a skill is added, updated, or removed, update `skills-catalog.json` and `README.md`, then run `python scripts/validate.py` before committing.

---

## Repository Structure

```text
AgentSkills/
├── AGENTS.md              # Universal agent instructions (this file)
├── CLAUDE.md              # Claude Code entrypoint referencing AGENTS.md
├── README.md              # Public index, install instructions, and skill catalog table
├── LICENSE                # MIT License
├── skills-catalog.json    # Machine-readable catalog (categories, tags, compatibility)
├── scripts/
│   └── validate.py        # Zero-dependency validator for structure, frontmatter, and sync
└── skills/
    └── <skill-name>/
        ├── SKILL.md       # Required: YAML frontmatter (`name`, `description`) + instructions
        ├── scripts/       # Optional: helper scripts
        ├── references/    # Optional: detailed reference docs
        ├── examples/      # Optional: sample inputs/outputs
        ├── resources/     # Optional: templates or data files
        └── assets/        # Optional: images or static assets
```

---

## Locating a Local Skill to Publish

When the user asks to push or publish `<skill-name>` to `AgentSkills` without specifying a path, search common agent skill locations in order:

1. Active workspace directories (if invoked from another repo):
   - `.agents/skills/<skill-name>/`
   - `.claude/skills/<skill-name>/`
   - `.codex/skills/<skill-name>/`
   - `.cursor/skills/<skill-name>/`
2. User-global directories:
   - `~/.gemini/config/skills/<skill-name>/` (Antigravity)
   - `~/.agents/skills/<skill-name>/` (Universal / `skills` CLI)
   - `~/.claude/skills/<skill-name>/` (Claude Code)
   - `~/.codex/skills/<skill-name>/` (Codex)
   - `~/.cursor/skills/<skill-name>/` (Cursor)

If the same `<skill-name>` exists in multiple places with different contents, ask the user which copy to publish.

---

## Publishing Workflow (Add or Update a Skill)

Follow these exact steps whenever the user asks to add or update a skill in this repository:

1. **Inspect Source:** Read `<source-dir>/SKILL.md` and list all files in `<source-dir>`.
   - Verify `SKILL.md` has valid YAML frontmatter with `name` (lowercase hyphenated, matching `<skill-name>`) and `description`.
   - Check for private credentials, personal identifiers, hardcoded local filesystem paths, or stray archives (`.zip`, `.rar`, `.7z`). Warn the user if sensitive content is found; skip archive files.
2. **Copy Unpacked Files:** Copy `<source-dir>` to `skills/<skill-name>/`, keeping `SKILL.md` verbatim unless the user asks for edits, along with standard subdirectories (`scripts/`, `references/`, `examples/`, `resources/`, `assets/`).
3. **Update `skills-catalog.json`:**
   - Keep `skills` sorted alphabetically by `name`.
   - Add or update the skill object:
     ```json
     {
       "name": "<skill-name>",
       "path": "skills/<skill-name>",
       "category": "<existing-category-from-categories-map>",
       "summary": "<concise one-sentence summary>",
       "compatibility": ["universal"],
       "tags": ["<tag1>", "<tag2>"],
       "added": "YYYY-MM-DD"
     }
     ```
   - Use `"compatibility": ["universal"]` when the skill works across harnesses, or list specific harnesses (e.g., `["antigravity"]`, `["claude-code"]`, `["codex"]`) when it depends on harness-specific tools or slash commands.
   - If a new category is needed, add it to the top-level `categories` map in `skills-catalog.json`.
4. **Update `README.md`:**
   - Keep the **Available Skills** table sorted alphabetically by skill name and aligned with `skills-catalog.json`.
   - Link each skill to `skills/<skill-name>/SKILL.md`.
5. **Validate:**
   ```bash
   python scripts/validate.py
   ```
   Fix any reported issues before committing.
6. **Commit & Push:**
   - Stage changes and commit with a clear message:
     - New skill: `feat(skills): add <skill-name>`
     - Updated skill: `chore(skills): update <skill-name>`
   - Push to `origin main` (unless the user asked to hold off on pushing).
