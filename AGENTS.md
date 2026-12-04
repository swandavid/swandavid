# AGENTS.md

## Agent skills

### Issue tracker

Issues are tracked in GitHub Issues on `swandavid/swandavid` via the `gh` CLI. See `docs/agents/issue-tracker.md`.

### Triage labels

Default vocabulary: `needs-triage`, `needs-info`, `ready-for-agent`, `ready-for-human`, `wontfix`. See `docs/agents/triage-labels.md`.

### Domain docs

Single-context: one `GLOSSARY.md` and `docs/adr/` at the repo root. See `docs/agents/domain.md`.

## Development

- `today.py` wires the build together: `github_client` (every GitHub call), `loc_ledger` (incremental lines-of-code count + cache), `profile_facts` (reads `profile.toml`), `run_report` (build-log timing), and `render` (draws `profile.svg`).
- Card facts (name, role, contact rows) live in `profile.toml`; edit that file instead of code.
- Tests: `python -m unittest` from the repo root (stdlib only; needs `python-dateutil` from `cache/requirements.txt`). CI runs them before every build.
