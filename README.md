# AgentSkills

A curated public library of reusable AI agent skills following the open [`SKILL.md`](https://agentskills.io) format—compatible with **Antigravity**, **Claude Code**, **OpenAI Codex**, **Gemini CLI**, **Cursor**, and the universal `skills` CLI.

---

## Available Skills

| Skill | Category | Compatibility | Description |
| :--- | :--- | :--- | :--- |
| [`plan-audit`](skills/plan-audit/SKILL.md) | `verification` | `universal` | Audits the codebase strictly up to the current active/completed phase or stage of an implementation plan, fixing gaps and unintended mocks while preserving tagged future-phase stubs. |
| [`plan-execute`](skills/plan-execute/SKILL.md) | `planning` | `antigravity` | Autonomously executes a staged implementation plan stage by stage via `run_workflow`, spawning a fresh implementer and repeated `plan-audit` agents until zero gaps and zero audit edits remain. *(Uses Antigravity `run_workflow`, `define_subagent`, and bundled Python scripts.)* |
| [`plan-stage`](skills/plan-stage/SKILL.md) | `planning` | `antigravity` | Stages any implementation plan into model-assigned execution stages with a Stage Tracker in `docs/STAGED_PLAN_<NAME>.md` and self-contained `/goal` prompts in a sibling `docs/STAGED_PLAN_<NAME>.prompts.md` file. *(Uses Antigravity `/goal`, `antigravity-guide`, and live model catalog.)* |

---

## Installation

### Option 1: Universal `skills` CLI

Install all skills or pick a specific skill using the open Skills CLI:

```bash
# Install all skills from this repository
npx skills add tger92/AgentSkills

# Install a single skill
npx skills add tger92/AgentSkills --skill plan-audit
```

### Option 2: Manual Installation

Copy any folder from `skills/<skill-name>/` into the skill directory used by your agent harness:

| Harness / Scope | Target Directory |
| :--- | :--- |
| **Project-local (Universal / Antigravity / Codex)** | `<project>/.agents/skills/<skill-name>/` |
| **Project-local (Claude Code)** | `<project>/.claude/skills/<skill-name>/` |
| **Global (Antigravity)** | `~/.gemini/config/skills/<skill-name>/` |
| **Global (Claude Code)** | `~/.claude/skills/<skill-name>/` |
| **Global (Codex)** | `~/.codex/skills/<skill-name>/` |
| **Global (Universal)** | `~/.agents/skills/<skill-name>/` |

---

## Repository Structure

```text
AgentSkills/
├── AGENTS.md              # Publishing rules & conventions for all AI agents
├── CLAUDE.md              # Claude Code entrypoint (@AGENTS.md)
├── README.md              # Public overview, install guide, and skill catalog
├── LICENSE                # MIT License
├── skills-catalog.json    # Machine-readable catalog (categories, tags, compatibility)
├── scripts/
│   └── validate.py        # Zero-dependency validator for structure & catalog sync
└── skills/
    └── <skill-name>/
        ├── SKILL.md       # Required skill instructions & YAML frontmatter
        ├── scripts/       # Optional helper scripts
        ├── references/    # Optional reference documentation
        ├── examples/      # Optional usage examples
        ├── resources/     # Optional templates or data files
        └── assets/        # Optional static assets
```

---

## Publishing a New Skill

Only curated skills explicitly selected for public release live in this repository. AI agents working on this repo follow [`AGENTS.md`](AGENTS.md) (and [`CLAUDE.md`](CLAUDE.md)):

1. Place the unpacked skill at `skills/<skill-name>/SKILL.md` (no nested category folders inside `skills/`).
2. Register the skill in [`skills-catalog.json`](skills-catalog.json) (sorted alphabetically).
3. Add the skill row to the **Available Skills** table above (sorted alphabetically).
4. Run the validator before committing:

```bash
python scripts/validate.py
```

---

## License

[MIT](LICENSE)
