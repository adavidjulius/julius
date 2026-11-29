# Strict Language Priority Rule (TypeScript ONLY)

1. **TypeScript ONLY - Absolute Requirement**:
   - Every agent operating in Julius MUST write ALL new code, features, modules, scripts, tools, and UI **strictly and exclusively in TypeScript (`.ts` / `.tsx`)**.
   - Writing new Python code is STRICTLY FORBIDDEN.
   - All new developer utilities, automation scripts, tests, and interfaces must be written in TypeScript (`tsx`, `node`, `bun`).
   - Existing Python code (`src/`, `.venv/`) is frozen legacy/maintenance only, undergoing phased migration to TypeScript.
   - **Refactoring Exception (Structural Maintenance Only):** Structural decomposition of existing legacy Python monoliths in `src/` into cohesive submodules is permitted strictly for maintenance and security hardening with zero net-new Python features; all new tooling, UI, and parity test runners must be written in TypeScript.

2. **Cursor Standard**:
   - All interfaces must display a normal cursor (standard arrow pointer and normal block cursor), never an I-beam text-selection cursor on general app surfaces.
