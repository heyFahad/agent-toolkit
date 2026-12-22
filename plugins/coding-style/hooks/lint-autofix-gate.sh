#!/bin/bash
# Fix the style of JS/TS files edited by Claude Code or Codex, and tell the
# agent about the issues that are left. The linter is the plugin's own: a pinned
# Oxlint, installed once into a cache folder, so the result doesn't depend on
# what the edited repo has installed or how it configures it. Oxfmt comes along
# to format files in projects that have no formatter.
#
# Turn it off for a repo in
# ${XDG_CONFIG_HOME:-$HOME/.config}/agent-toolkit/coding-style.local.json:
#   {"repos": {"<owner/name, or the repo's path>": {"enabled": false}}}
set -uo pipefail

INPUT=$(cat)
LINTER_SOURCE="$(cd "$(dirname "${BASH_SOURCE[0]}")/../linter" && pwd)"
CACHE_DIR="${XDG_CACHE_HOME:-$HOME/.cache}/agent-toolkit/coding-style"
INSTALL_SECONDS="${CODING_STYLE_INSTALL_SECONDS:-80}"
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

# said_recently NAME MINUTES: whether NAME was already reported in that time.
# If not, it counts as reported from now on, so report it.
said_recently() {
  [ -z "$(find "$CACHE_DIR/$1" -mmin "-$2" 2>/dev/null)" ] || return 0
  mkdir -p "$CACHE_DIR"
  touch "$CACHE_DIR/$1"
  return 1
}

# check_node: whether Node.js is new enough for the linter and its plugins.
check_node() {
  node -e 'const [major, minor] = process.versions.node.split(".").map(Number);
    process.exit(major > 22 || (major === 22 && minor >= 13) || (major === 20 && minor >= 19) ? 0 : 1)' \
    >/dev/null 2>&1 && return 0
  said_recently node-too-old 10 ||
    echo 'the linter needs Node.js 20.19, 22.13 or later on PATH, so style rules are not being applied.'
  return 1
}

# install_linter: sets LINTER to the installed linter's folder. The folder is
# named after the linter files' content, so a plugin update that changes them
# gets a fresh install.
install_linter() {
  local staging output pid status seconds=0 failed="$CACHE_DIR/install-failed"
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

  # Give up well before the hook's own timeout, which would kill the hook
  # before it can say anything. Job control gives the install a process group
  # of its own, so its children stop with it.
  set -m
  (cd "$staging" && exec pnpm install --frozen-lockfile --ignore-scripts --ignore-workspace \
    --reporter=append-only --config.fetch-retries=1 --config.fetch-timeout=20000) </dev/null >"$staging/install.log" 2>&1 &
  pid=$!
  set +m
  # That also shields it when the hook is stopped, so pass the signal on.
  # shellcheck disable=SC2064
  trap "kill -- -$pid 2>/dev/null; rm -rf '$staging'; exit 1" TERM INT HUP
  while kill -0 "$pid" 2>/dev/null && [ "$seconds" -lt "$INSTALL_SECONDS" ]; do
    sleep 1
    seconds=$((seconds + 1))
  done
  if kill -- "-$pid" 2>/dev/null; then
    echo "Stopped after $INSTALL_SECONDS seconds." >>"$staging/install.log"
  fi

  wait "$pid" 2>/dev/null
  status=$?
  trap - TERM INT HUP

  if [ "$status" -ne 0 ]; then
    output=$(tail -n 15 "$staging/install.log")
    rm -rf "$staging"
    touch "$failed"
    printf 'could not install its linter, so style rules are not being applied. Next try in 10 minutes.\n\n%s\n' "$output"
    return 1
  fi

  # Another edit may finish installing at the same moment. Unlike mv, which would
  # move this copy inside the other one, a plain rename then fails.
  node -e 'require("fs").renameSync(...process.argv.slice(1))' "$staging" "$LINTER" 2>/dev/null ||
    rm -rf "$staging"
  rm -f "$failed"
}

oxlint() {
  OXLINT_TSGOLINT_PATH="$LINTER/node_modules/.bin/tsgolint" \
    "$LINTER/node_modules/.bin/oxlint" --disable-nested-config --no-ignore --format=unix "$@" 2>&1
}

# sets_indentation FILE EXTENSION: whether that .editorconfig sets the
# indentation of files with the extension, in a [*] section or one that names it.
sets_indentation() {
  awk -v extension="$2" '
    /^[[:space:]]*\[/ {
      applies = $0 ~ /^[[:space:]]*\[\*+\]/ || $0 ~ ("[^a-z0-9]" extension "[^a-z0-9]")
      next
    }
    applies && tolower($0) ~ /^[[:space:]]*(indent_size|tab_width)[[:space:]]*=[[:space:]]*[0-9]/ { found = 1 }
    END { exit !found }' "$1"
}

# find_format_config DIR NAME: sets FORMAT_CONFIG to the config to format DIR's files
# with, or to nothing if the project has its own formatter. Looks from DIR up to
# the repo's root.
find_format_config() {
  local dir=$1 extension=${2##*.} root file editorconfig=''
  root=$(git -C "$dir" rev-parse --show-toplevel 2>/dev/null) || root=/
  FORMAT_CONFIG=''
  local config="$LINTER/oxfmtrc.json"

  while :; do
    for file in "$dir"/.prettierrc* "$dir"/prettier.config.* "$dir"/.oxfmtrc.* "$dir"/oxfmt.config.* \
      "$dir"/biome.json* "$dir"/.biome.json* "$dir"/dprint.json* "$dir"/.dprint.json*; do
      [ ! -e "$file" ] || return 0
    done
    if [ -f "$dir/package.json" ] && jq -e '.prettier != null or
      ((.dependencies // {}) + (.devDependencies // {}) |
        has("prettier") or has("oxfmt") or has("@biomejs/biome") or has("dprint"))' \
      "$dir/package.json" >/dev/null 2>&1; then
      return 0
    fi
    # Oxfmt only reads the nearest one.
    if [ -z "$editorconfig" ] && [ -f "$dir/.editorconfig" ]; then
      editorconfig="$dir/.editorconfig"
      ! sets_indentation "$editorconfig" "$extension" || config="$LINTER/oxfmtrc.editorconfig.json"
    fi
    [ "$dir" != "$root" ] && [ "$dir" != / ] || break
    dir=$(dirname "$dir")
  done
  FORMAT_CONFIG=$config
}

# formatted DIR NAME: formats stdin as the file NAME in DIR.
formatted() {
  (cd "$1" && "$LINTER/node_modules/.bin/oxfmt" -c "$FORMAT_CONFIG" --stdin-filepath "$2" 2>/dev/null)
}

# committed_as DIR NAME: the file's path in the last commit, which is the old
# one after a staged rename.
committed_as() {
  local path old new
  path="$(git -C "$1" rev-parse --show-prefix 2>/dev/null)$2" || return
  if git -C "$1" cat-file -e "HEAD:$path" 2>/dev/null; then
    printf '%s' "$path"
    return
  fi
  while IFS= read -r -d '' _ && IFS= read -r -d '' old && IFS= read -r -d '' new; do
    if [ "$new" = "$path" ]; then
      printf '%s' "$old"
      return
    fi
  done < <(git -C "$1" diff --cached -M --diff-filter=R --name-status -z HEAD 2>/dev/null)
  return 1
}

# already_formatted DIR NAME COMMAND...: whether COMMAND prints the file's
# content in our format.
already_formatted() {
  local dir=$1 name=$2
  shift 2
  [ "$("$@" | formatted "$dir" "$name" | cksum)" = "$("$@" | cksum)" ]
}

# shellcheck disable=SC2329 # already_formatted calls it.
original_file() {
  jq -j '.tool_response.originalFile' <<<"$INPUT"
}

# should_format DIR NAME ORIGIN: whether to format the file. Oxfmt rewrites whole
# files, so one that existed in another format is left alone: the edit would get
# lost among the changed lines. ORIGIN is "created" or "moved" if the tool said so.
should_format() {
  local committed
  find_format_config "$1" "$2"
  [ -n "$FORMAT_CONFIG" ] || return 1

  if committed=$(committed_as "$1" "$2"); then
    already_formatted "$1" "$2" git -C "$1" show "HEAD:$committed"
  elif [ "$3" = created ]; then
    return 0
  elif [ "$3" = moved ]; then
    return 1
  elif git -C "$1" rev-parse -q --verify HEAD >/dev/null 2>&1; then
    # Not committed yet, so new.
    return 0
  else
    # Without history, go by what the file held before this edit.
    jq -e '.tool_response | objects | .originalFile | strings' <<<"$INPUT" >/dev/null &&
      already_formatted "$1" "$2" original_file
  fi
}

# format_file DIR NAME: formats the file, unless it has a syntax error. Writing
# into the file keeps its mode, and a variable would drop NUL bytes.
format_file() {
  local result
  result=$(mktemp) || return
  if formatted "$1" "$2" <"$1/$2" >"$result" && [ -s "$result" ] && ! cmp -s "$result" "$1/$2"; then
    cat "$result" >"$1/$2"
  fi
  rm -f "$result"
}

# lint_file PATH ORIGIN
lint_file() {
  local dir name before output status promises tsconfig format=false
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
  check_node && install_linter || return

  ! should_format "$dir" "$name" "$2" || format=true

  # One fix can make room for another, so repeat until the file settles. Format
  # before the last run, which reports line numbers.
  for _ in 1 2 3 4 5 6; do
    before=$(cksum <"$dir/$name")
    output=$(cd "$dir" && oxlint -c "$LINTER/oxlintrc.json" --fix "$name")
    status=$?
    if [ "$format" = true ] && [ "$(cksum <"$dir/$name")" = "$before" ]; then
      format=false
      format_file "$dir" "$name"
    fi
    [ "$(cksum <"$dir/$name")" != "$before" ] || break
  done
  # Warnings alone aren't worth a report, and neither is a minified file, which
  # Oxlint refuses to lint.
  if [ "$status" -eq 0 ] || [[ "$output" = 'No files found to lint'* ]]; then
    output=''
  fi

  if [[ "$name" = *.tsx ]]; then
    # A tsconfig with options TypeScript 7 dropped stops this rule. That's the
    # project's choice, so mention it once a day and leave out the details.
    promises=$(cd "$dir" && oxlint -c "$LINTER/oxlintrc.types.json" --type-aware "$name")
    if [[ "$promises" = *'(tsconfig-error)'* ]]; then
      tsconfig=${promises%%:*}
      [[ "$tsconfig" = /* ]] || tsconfig="$dir/$tsconfig"
      said_recently "tsconfig-$(git hash-object --stdin <<<"$tsconfig")" 1440 ||
        output="${output:+$output$'\n'}Could not check no-misused-promises: TypeScript 7 rejects $tsconfig."
    else
      promises=$(grep -F 'no-misused-promises' <<<"$promises")
      [ -z "$promises" ] || output="${output:+$output$'\n'}$promises"
    fi
  fi

  if [ -n "$output" ]; then
    printf '%s has remaining lint issues after auto-fix:\n\n%s\n' "$dir/$name" "$output"
  fi
}

if [ "$(jq -r '.tool_name' <<<"$INPUT")" = apply_patch ]; then
  # Codex reports the files the patch actually changed, including move targets.
  issues=$(
    while IFS= read -r change; do
      path=${change:2}
      origin=''
      if [[ "$change" = 'A '* ]]; then
        origin=created
      elif jq -e --arg name "/${path##*/}" '[.tool_input | .. | strings | split("\n")[] |
        select(startswith("*** Move to: ")) | "/" + .[13:] | endswith($name)] | any' <<<"$INPUT" >/dev/null; then
        origin=moved
      fi
      lint_file "$path" "$origin"
    done < <(jq -r '.tool_response | strings | split("\n") |
      index("Success. Updated the following files:") as $start |
      select($start != null) | .[$start + 1:][] |
      select(startswith("A ") or startswith("M "))' <<<"$INPUT")
  )
else
  origin=$(jq -r '.tool_response | objects | if .type == "create" then "created" else "" end' <<<"$INPUT")
  issues=$(lint_file "$(jq -r '.tool_input.file_path // ""' <<<"$INPUT")" "$origin")
fi

if [ -n "$issues" ]; then
  # Plain output from a PostToolUse hook doesn't reach the agent.
  jq -n --arg issues "coding-style lint-autofix-gate: $issues" \
    '{hookSpecificOutput: {hookEventName: "PostToolUse", additionalContext: $issues}}'
fi

exit 0
