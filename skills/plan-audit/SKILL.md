---
name: plan-audit
description: Audits the codebase strictly up to the current active/completed phase of the implementation plan, fixing gaps and unintended mocks while preserving intentional stubs for future phases, and verifies with build/test commands.
---

# Phase-Scoped Plan vs. Codebase Audit

When invoked (e.g., `/plan-audit` or `/plan-audit Phase 2`), execute this strict phase-bounded audit:

## 1. Establish the Phase Boundary
- Locate the active implementation plan artifact.
- Identify the **Target Phase (`N`)** (specified by the user or inferred as the most recently completed phase).
- Partition the plan into two strict zones:
  - **In-Scope (`Phases 1 through N`):** Must be 100% production-ready, wired up, and bug-free.
  - **Out-of-Scope (`Phases N+1 and beyond`):** Future work. Do NOT implement these yet.

## 2. Hunt Gaps & Defects in `Phases 1 through N`
- **Requirement Check:** Compare every line item in `Phases 1 through N` against the codebase. Flag any skipped logic, missing edge cases, or broken types.
- **Unintended Mocks:** Search modified files for `TODO`, `FIXME`, `mock`, `stub`, `placeholder`, or hardcoded dummy data.
  - *If it belongs to `Phases 1 through N`:* **Delete the mock and write the real implementation.**
  - *If it belongs to `Phases N+1+`:* **Leave it untouched**, provided it is tagged (e.g., `// STUB(Phase 3): ...`) and does not break compilation or runtime execution.
- **Dead Code & Wiring:** Verify that all functions, routes, state handlers, and UI elements from `Phases 1 through N` are actively imported and connected.

## 3. Remediate & Run Automated Verification Gate
1. Fix every `GAP`, bug, and unintended mock found within `Phases 1 through N`.
2. Inspect the project root (e.g., `package.json`, `pyproject.toml`, `Cargo.toml`, `go.mod`, `Makefile`) to identify the project's **type-checker, linter, build, and test commands**.
3. Run those verification commands via the terminal:
   - *Type-check / Build:* Confirm zero compilation or type errors (including verifying that `Phase N+1+` stubs satisfy strict types).
   - *Tests:* Run existing unit/integration tests for `Phases 1 through N`. If a newly implemented Phase `N` feature lacks basic test coverage, write and run tests for it.
4. If any check fails, diagnose and fix the failure, then re-run until all checks pass.

## 4. Final Audit Report
Output a concise **Phase 1–N Audit Summary** containing:
- A table mapping each requirement in `Phases 1 through N` to its status (`PASS` or `FIXED`) and file path.
- A list of preserved future stubs (`STUB(Phase X)`).
- Confirmation of passing build, type-check, and test outputs before asking to proceed to `Phase N+1`.
