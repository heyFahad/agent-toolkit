---
name: coding-style-defaults
description: Intent behind this toolkit's default JS/TS coding style, and the judgment calls this plugin's linter can't make on its own. Use when generating or editing JS/TS code, when the lint-autofix-gate hook's output disagrees with a repo's own lint config, or when the hook should be turned off for a repo.
metadata:
  category: coding-style
---

# Coding style preferences (JavaScript/TypeScript)

The `lint-autofix-gate` hook fixes most of this on every edited `.js`, `.jsx`, `.ts` and `.tsx` file, and reports what it couldn't fix. So these rules don't depend on being remembered. This skill covers what the linter can't decide on its own.

The hook uses its own pinned Oxlint, never the repo's linter or lint config, so the rules are the same in every repo. It installs Oxlint and Oxfmt with pnpm on the first edit, into `${XDG_CACHE_HOME:-~/.cache}/agent-toolkit/coding-style`, which needs Node.js 20.19, 22.13 or later, pnpm and network access once. If that fails, the hook says so and tries again after 10 minutes. It skips `node_modules` and files git ignores.

## What's mechanically enforced (see `linter/oxlintrc.json`)

- Always brace conditionals/loops, blank line after.
- Arrow functions: explicit block body + explicit `return` (exception: `jest.mock(...)` factory callbacks, approximated by leaving arrow functions alone in test files).
- Import ordering and grouping. Skipped in a file that marks an import's position with a disable comment for `import/order` or turns that rule off, or that calls something on a `require` line (`require('./tracer').init()`).
- No leading/trailing-underscore identifiers except `_id`.
- Prefer object destructuring for a single property, unless the variable has a type annotation or the object is `process`, `import.meta` or their `env`, or starts with a capital (it could be an enum).
- `parseInt` radix only when it isn't 10. A redundant radix is reported, not fixed: if the text can start with `0x`, keep it with a disable comment for `radix`.
- `.tsx` only: no misused promises, except async functions passed as JSX event handlers. It can't run when TypeScript 7 rejects the tsconfig (`baseUrl`, for example); the hook says so once a day.

## What's a judgment call, not a lint rule

**`console.*` usage.** The rule is "prefer avoiding `console.*` in application code where the project already has structured logging, but match an existing repo's own established pattern when one exists" (e.g. a repo whose error middleware already uses `console.error` deliberately shouldn't get a divergent logging call bolted on next to it). Whether a repo "already has structured logging" isn't something a lint rule can determine. Check the surrounding code before adding or flagging a `console.*` call. The config sets `no-console` to `warn` rather than `error` for this reason.

**Formatting.** In a project without a formatter, the hook also formats the file with its own pinned Oxfmt (4 spaces, 120 columns, single quotes; an `.editorconfig` indentation wins). Oxfmt rewrites whole files, so the hook only formats new files and ones that already had this format in the last commit (or before the edit, if there are no commits). The text in templates such as `` html`...` `` stays as written. Don't reformat the others unless the user asks.

A project has a formatter if there's a config file or a `package.json` entry for Prettier, Oxfmt, Biome or dprint between the file and the repo root. There, a lint fix can leave `{return x + 1}` on one line, so run the project's formatter afterwards.

## When the config disagrees with a repo's real lint setup

**A project's own actual, currently-enforced lint config wins when it visibly conflicts with a rule here.** Never fight a repo's real CI. But flag the conflict when it comes up rather than silently picking a side, so the conflict can be resolved deliberately (e.g. updating the repo's config, or deciding this default doesn't apply here). This is about default output for new code, not something to bulk-retrofit onto a repo's existing code or its own ESLint config.

To turn the hook off for a repo, ask the user, then add it to `${XDG_CONFIG_HOME:-~/.config}/agent-toolkit/coding-style.local.json`. The key is the repo's lowercase `owner/name`, or its full path when it has no `origin`:

```json
{ "repos": { "acme/api": { "enabled": false } } }
```

This skill is about writing/editing code inside an already-scaffolded project. For default Node.js version and package-manager choices when starting a brand-new project, see the `nodejs-toolchain-defaults` skill instead. That's a different trigger (scaffolding, not editing) and it ages differently: those defaults shift every few months as Node ships new majors, so they're written to stay current rather than naming a specific version.

## Why this lives here and not hand-applied per edit

The original ask was for generated code to already look like it was hand-written to this standard, independent of whatever a given repo's own config does or doesn't enforce, not to change any repo's actual lint rules or retroactively reformat its existing code. Prose alone didn't hold this reliably. The `lint-autofix-gate` hook is what actually closes the loop by running immediately after every edit.
