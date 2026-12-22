# Contributing to agent-toolkit

Use Python 3 to run the Codex discovery check. The checks use the standalone `claude` and `codex` CLIs, and the `coding-style` hook's test needs Node.js, pnpm and network access.

The `coding-style` hook's linter and formatter are pinned in `plugins/coding-style/linter`. After changing a version in its `package.json`, run `pnpm install --lockfile-only` there and commit `pnpm-lock.yaml`.

## Test a change locally, before pushing anywhere

Both Claude Code and Codex can add a marketplace straight from a local directory, so there's no need to push to GitHub first:

```bash
claude plugin marketplace add /path/to/agent-toolkit
claude plugin install git-workflow@agent-toolkit
```

```bash
codex plugin marketplace add /path/to/agent-toolkit
codex plugin add git-workflow@agent-toolkit
```

Run `python3 scripts/check-codex-plugins.py` to install the checkout and verify discovery in an isolated Codex settings directory. Run `claude plugin validate plugins/<name>` to validate a Claude Code package and `claude plugin validate plugins/<name>/skills --strict` to check its skills.

## Repo layout

- `AGENTS.md` holds the standing rules that apply even when plugins are unavailable.
- `plugins/<name>/` contains both hosts' manifests, the shared hook scripts, and the canonical skills with their supporting files and tests.
- `.claude-plugin/marketplace.json` and `.agents/plugins/marketplace.json` point to the same directories in each host's format.

Edit a skill directly under `plugins/<name>/skills/`. Keep its references and helpers inside the package so each host can load them from its own plugin cache. `npx skills add . --list` lists the standalone skills from the same directories.

Claude Code reads `plugins/<name>/hooks/hooks.json`. The Codex manifest selects `hooks/codex.json` in the same package. Both definitions can call the same scripts. CI checks that Codex discovers each shared command hook for the same event.

Check the event payload and decision when porting a hook. Codex sends `PostToolUse` for failed Bash commands and its payload omits the exit status. The PR reminders use a `PreToolUse` rewrite to emit a success marker for standalone PR commands. Codex continues a tool call after an unsupported `permissionDecision: "ask"` response, so its label gate denies the action and the `check-pr` skill guides the user through applying the label. The Claude Code agent handlers stay in its config. [Codex hook reference](https://learn.chatgpt.com/docs/hooks)

## CI

Every push and PR to `main` (`.github/workflows/validate.yml`) checks:

- the Claude Code marketplace manifest, with `claude plugin validate --strict`
- the shared marketplace paths, enabled Codex plugins, and discovered skills and command hooks in an isolated settings directory
- every Claude Code package and each package's canonical skills, using strict validation for the skills
- every shell script under `plugins/` for valid Bash syntax and the executable bit
- every `*.test.sh` under `plugins/` using Bash
- every `hooks.json`'s `if` patterns, for valid wildcard syntax (`claude plugin validate` never reads `hooks.json` at all, so this is the only check that catches it)

Run the same checks locally before opening a PR; the commands are in `.github/workflows/validate.yml`.
