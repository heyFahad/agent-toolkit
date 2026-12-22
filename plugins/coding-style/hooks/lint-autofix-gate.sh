#!/bin/bash
# Fix the style of JS/TS files edited by Claude Code or Codex, and tell the
# agent about the issues that are left. The linter is the plugin's own: a pinned
# Oxlint, installed once into a cache folder, so the result doesn't depend on
# what the edited repo has installed or how it configures it.
#
# Turn it off for a repo in
# ${XDG_CONFIG_HOME:-$HOME/.config}/agent-toolkit/coding-style.local.json:
#   {"repos": {"<owner/name, or the repo's path>": {"enabled": false}}}
set -uo pipefail

INPUT=$(cat)
LINTER_SOURCE="$(cd "$(dirname "${BASH_SOURCE[0]}")/../linter" && pwd)"
CACHE_DIR="${XDG_CACHE_HOME:-$HOME/.cache}/agent-toolkit/coding-style"
SETTINGS="${XDG_CONFIG_HOME:-$HOME/.config}/agent-toolkit/coding-style.local.json"

# enabled_for DIR: whether the hook is on for the repo DIR is in. Prints an
# error if the settings can't be read.
enabled_for() {
  local root key
  [ -s "$SETTINGS" ] || return 0
  jq -e . "$SETTINGS" >/dev/null || return 1
  root=$(git -C "$1" rev-parse --show-toplevel 2>/dev/null) || return 0
  # Lowercase owner/name from origin's URL, the key verify.local.json uses.
  key=$(git -C "$root" remote get-url origin 2>/dev/null |
    sed -E 's#\.git/?$##; s#/$##; s#^[^:]+:(//[^/]+/)?##' |
    awk -F/ '{ if (NF >= 2) print $(NF-1) "/" $NF; else print $NF }' | tr '[:upper:]' '[:lower:]')
  jq -e --arg key "$key" --arg root "$root" \
    '[.repos[$key, $root].enabled] | all(. != false)' "$SETTINGS" >/dev/null
}

# install_linter: sets LINTER to the installed linter's folder. The folder is
# named after the linter files' content, so a plugin update that changes them
# gets a fresh install.
install_linter() {
  local staging output failed="$CACHE_DIR/install-failed"
  LINTER="$CACHE_DIR/$(cat "$LINTER_SOURCE"/* | git hash-object --stdin)"
  [ ! -d "$LINTER" ] || return 0

  # After a failure, wait before trying again, so that working offline doesn't
  # slow down every edit.
  [ -z "$(find "$failed" -mmin -10 2>/dev/null)" ] || return 1

  mkdir -p "$CACHE_DIR"
  # Left behind by installs that were killed halfway.
  find "$CACHE_DIR" -maxdepth 1 -name 'staging.*' -mmin +10 -exec rm -rf {} +
  staging=$(mktemp -d "$CACHE_DIR/staging.XXXXXX") || return 1
  cp "$LINTER_SOURCE"/* "$staging"

  if ! output=$(cd "$staging" && pnpm install --frozen-lockfile --ignore-scripts --ignore-workspace \
    --reporter=append-only --config.fetch-retries=1 --config.fetch-timeout=20000 2>&1); then
    rm -rf "$staging"
    touch "$failed"
    printf 'could not install its linter, so style rules are not being applied. Next try in 10 minutes.\n\n%s\n' "$(tail -n 15 <<<"$output")"
    return 1
  fi

  # Another edit may have finished installing in the meantime.
  if [ -d "$LINTER" ]; then
    rm -rf "$staging"
  else
    mv "$staging" "$LINTER"
  fi
  rm -f "$failed"
}

oxlint() {
  OXLINT_TSGOLINT_PATH="$LINTER/node_modules/.bin/tsgolint" \
    "$LINTER/node_modules/.bin/oxlint" --disable-nested-config --format=unix "$@" 2>&1
}

lint_file() {
  local dir name before output status promises
  case "$1" in
    *.js|*.jsx|*.ts|*.tsx) ;;
    *) return ;;
  esac
  [ -f "$1" ] || return
  dir=$(cd "$(dirname "$1")" && pwd -P)
  name=$(basename "$1")

  # Leave dependencies and build output alone.
  case "$dir/" in */node_modules/*) return ;; esac
  ! git -C "$dir" check-ignore -q "$name" 2>/dev/null || return

  if ! output=$(enabled_for "$dir" 2>&1); then
    [ -z "$output" ] || printf 'could not read %s, so no file is being linted: %s\n' "$SETTINGS" "$output"
    return
  fi
  install_linter || return

  # One fix can make room for another, so repeat until the file settles.
  for _ in 1 2 3 4 5; do
    before=$(cksum <"$dir/$name")
    output=$(cd "$dir" && oxlint -c "$LINTER/oxlintrc.json" --fix "$name")
    status=$?
    [ "$(cksum <"$dir/$name")" != "$before" ] || break
  done
  # Warnings alone aren't worth a report.
  [ "$status" -ne 0 ] || output=''

  if [[ "$name" = *.tsx ]]; then
    # Keep only the rule's own lines: a tsconfig that TypeScript 7 rejects is
    # reported as an issue too, and isn't this hook's business.
    promises=$(cd "$dir" && oxlint -c "$LINTER/oxlintrc.types.json" --type-aware "$name" |
      grep -F 'no-misused-promises')
    [ -z "$promises" ] || output="${output:+$output$'\n'}$promises"
  fi

  if [ -n "$output" ]; then
    printf '%s has remaining lint issues after auto-fix:\n\n%s\n' "$dir/$name" "$output"
  fi
}

if [ "$(jq -r '.tool_name' <<<"$INPUT")" = apply_patch ]; then
  # Codex reports the files the patch actually changed, including move targets.
  issues=$(
    while IFS= read -r path; do
      lint_file "$path"
    done < <(jq -r '.tool_response | strings | split("\n") |
      index("Success. Updated the following files:") as $start |
      select($start != null) | .[$start + 1:][] |
      select(startswith("A ") or startswith("M ")) | .[2:]' <<<"$INPUT")
  )
else
  issues=$(lint_file "$(jq -r '.tool_input.file_path // ""' <<<"$INPUT")")
fi

if [ -n "$issues" ]; then
  # Plain output from a PostToolUse hook doesn't reach the agent.
  jq -n --arg issues "coding-style lint-autofix-gate: $issues" \
    '{hookSpecificOutput: {hookEventName: "PostToolUse", additionalContext: $issues}}'
fi

exit 0
