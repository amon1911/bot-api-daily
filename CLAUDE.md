# CLAUDE.md

@AGENTS.md

## Claude Code specifics

- Project rules live in `AGENTS.md` (imported above). Edit rules there, not here,
  so Claude Code and Windsurf never drift apart.
- Some guardrails are also enforced by `.claude/settings.json`
  (no reading or editing `.env`, no hand edits to `uv.lock`).
