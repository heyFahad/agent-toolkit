#!/bin/bash
# Runs the real linter: the hook's own install step downloads it once with pnpm
# into a scratch cache, so this needs network access.
set -euo pipefail

hook="$(cd "$(dirname "$0")/.." && pwd)/lint-autofix-gate.sh"
# The real path, so that the symlink case below is the only symlink.
scratch=$(cd "$(mktemp -d)" && pwd -P)
trap 'rm -rf "$scratch"' EXIT
export XDG_CACHE_HOME="$scratch/cache" XDG_CONFIG_HOME="$scratch/config"
cache="$XDG_CACHE_HOME/agent-toolkit/coding-style"

fail() {
  printf 'FAIL: %s\n' "$@" >&2
  exit 1
}

# run_hook PATH [RESPONSE]: what the agent is told after an edit to PATH, with
# RESPONSE as the tool's own result.
run_hook() {
  local output response=${2:-null}
  output=$(jq -n --arg path "$1" --argjson response "$response" \
    '{tool_name: "Edit", tool_input: {file_path: $path}, tool_response: $response}' | bash "$hook")
  [ -z "$output" ] || jq -er '.hookSpecificOutput | select(.hookEventName == "PostToolUse").additionalContext' <<<"$output"
}

expect_quiet() {
  local output
  output=$(run_hook "$@")
  [ -z "$output" ] || fail "unexpected output for $1" "$output"
}

expect_line() { grep -qF -- "$2" "$1" || fail "expected '$2' in $1:" "$(cat "$1")"; }

expect_untouched() {
  local before
  before=$(cat "$1")
  expect_quiet "$1"
  [ "$(cat "$1")" = "$before" ] || fail "$1 was changed" "$(cat "$1")"
}

unstyled='export const inc = (x) => x + 1;'
styled='=> {return x + 1}'

# A repo with no linter, no node_modules and no package.json.
repo="$scratch/repo"
mkdir -p "$repo/src" "$repo/dist" "$repo/node_modules/dep"
cd "$repo"
git init -q
git remote add origin git@github.com:Acme/Web.git
echo dist > .gitignore
# Prettier is this repo's own formatter, so these cases show the lint fixes alone.
echo '{}' > .prettierrc

# --- A failed install is reported once, then retried later ---------------
mkdir "$scratch/bin"
printf '#!/bin/bash\necho "pnpm error network unreachable" >&2\nexit 1\n' > "$scratch/bin/pnpm"
chmod +x "$scratch/bin/pnpm"
echo "$unstyled" > src/offline.js
output=$(PATH="$scratch/bin:$PATH" run_hook "$repo/src/offline.js")
[[ "$output" = *'could not install'*'network unreachable'* ]] || fail 'install failure not reported' "$output"
output=$(PATH="$scratch/bin:$PATH" run_hook "$repo/src/offline.js")
[ -z "$output" ] || fail 'install failure reported on every edit' "$output"
expect_line src/offline.js "$unstyled"

# Once the marker is old, it tries again. This time pnpm hangs.
touch -t 202001010000 "$cache/install-failed"
printf '#!/bin/bash\nsleep 300\n' > "$scratch/bin/pnpm"
SECONDS=0
output=$(PATH="$scratch/bin:$PATH" CODING_STYLE_INSTALL_SECONDS=2 run_hook "$repo/src/offline.js")
[[ "$output" = *'could not install'*'2 seconds'* ]] || fail 'stalled install not reported' "$output"
[ "$SECONDS" -lt 30 ] || fail "a stalled install held up the edit for $SECONDS seconds"

# A hook that is stopped mid-install takes the install with it.
rm "$cache/install-failed"
printf '#!/bin/bash\necho $$ > "%s"\nexec sleep 300\n' "$scratch/pnpm.pid" > "$scratch/bin/pnpm"
set -m
PATH="$scratch/bin:$PATH" run_hook "$repo/src/offline.js" > /dev/null 2>&1 &
group=$!
set +m
for _ in $(seq 50); do [ -s "$scratch/pnpm.pid" ] && break; sleep 0.2; done
kill -TERM -- "-$group"
wait "$group" 2>/dev/null || true
for _ in $(seq 25); do kill -0 "$(cat "$scratch/pnpm.pid")" 2>/dev/null || break; sleep 0.2; done
! kill -0 "$(cat "$scratch/pnpm.pid")" 2>/dev/null || fail 'the install outlived the hook'

printf '#!/bin/bash\nexit 1\n' > "$scratch/bin/node"
chmod +x "$scratch/bin/node"
output=$(PATH="$scratch/bin:$PATH" run_hook "$repo/src/offline.js")
[[ "$output" = *'Node.js 20.19'* ]] || fail 'old Node.js not reported' "$output"
output=$(PATH="$scratch/bin:$PATH" run_hook "$repo/src/offline.js")
[ -z "$output" ] || fail 'old Node.js reported on every edit' "$output"
[ -z "$(find "$cache" -name 'staging.*')" ] || fail 'failed installs left files behind'
rm -rf "$cache"
echo 'A failed or stalled install is reported once and retried later'

# --- Two edits at once share one install ---------------------------------
echo "$unstyled" > src/one.js
echo "$unstyled" > src/two.js
run_hook "$repo/src/one.js" > "$scratch/one.out" &
first=$!
run_hook "$repo/src/two.js" > "$scratch/two.out"
wait "$first"
[ ! -s "$scratch/one.out" ] && [ ! -s "$scratch/two.out" ] ||
  fail 'unexpected output from parallel edits' "$(cat "$scratch/one.out" "$scratch/two.out")"
expect_line src/one.js "$styled"
expect_line src/two.js "$styled"
[ "$(find "$cache" -mindepth 1 -maxdepth 1 | wc -l | tr -d ' ')" = 1 ] || fail 'leftovers in the cache' "$(ls "$cache")"
[ -z "$(find "$cache" -mindepth 2 -maxdepth 2 -name 'staging.*')" ] || fail 'one install was moved into the other'
[ ! -e "$repo/package.json" ] || fail 'the repo was changed by the install'
echo 'The linter installs once, outside the repo'

# --- The style rules, in each kind of file -------------------------------
for ext in js jsx ts tsx; do
  file="src/style.$ext"
  type='' markup="'x'"
  case $ext in ts*) type=': string' ;; esac
  case $ext in *x) markup='<b>x</b>' ;; esac
  cat > "$file" <<CODE
import { near } from './near';
import zed from 'zed';
import fs from 'node:fs';
// eslint-disable-next-line react-hooks/exhaustive-deps
export const view = () => $markup;
export function sign(value) {
  if (value < 0) return -1;
  return 1;
}
const settings = JSON.parse(fs.readFileSync(near(zed), 'utf8'));
export const { size: width } = settings;
export const size = settings.size;
export const mode$type = settings.mode;
// eslint-disable-next-line prefer-destructuring
export const kept = settings.kept;
export const count = parseInt(kept);
CODE
  output=$(run_hook "$repo/$file")
  [ -z "$output" ] || fail "unexpected issues in $file" "$output"
  [ "$(head -5 "$file")" = "import fs from 'node:fs';

import zed from 'zed';

import { near } from './near';" ] || fail "imports not sorted in $file" "$(cat "$file")"
  expect_line "$file" "=> {return $markup}"
  expect_line "$file" 'if (value < 0) {return -1;}'
  [ -z "$(grep -A1 'return -1;}' "$file" | tail -1)" ] || fail "no blank line after a block in $file" "$(cat "$file")"
  expect_line "$file" 'const {size} = settings;'
  expect_line "$file" 'const kept = settings.kept;'
  expect_line "$file" 'eslint-disable-next-line react-hooks/exhaustive-deps'
  [ -z "$type" ] || expect_line "$file" 'const mode: string = settings.mode;'
done
echo 'Style rules applied to .js, .jsx, .ts and .tsx files'

echo "jest.mock('x', () => ({ a: 1 }));" > src/mock.test.js
expect_untouched "$repo/src/mock.test.js"

# --- Fixes that would change what the code does --------------------------
cat > src/unsafe.ts <<'TS'
import { Color } from './color';
export const NEXT_PUBLIC_URL = process.env.NEXT_PUBLIC_URL;
export const VITE_KEY = import.meta.env.VITE_KEY;
export const cast = (process.env as any).cast;
export const Red = Color.Red;
// eslint-disable-next-line @typescript-eslint/prefer-destructuring
export const kept = Red.kept;
// eslint-disable-next-line radix -- a reason
export const ten = parseInt('1', 10);
// eslint-disable-next-line radix
export const split = parseInt(
  '1',
  10,
);
export function read() {
  const env = import.meta.env;

  return env;
}

export function readNode() {
  const env = process.env;

  return env;
}

/* eslint-disable prefer-destructuring */
export const off = Red.off;
/* eslint-enable prefer-destructuring */
TS
expect_untouched "$repo/src/unsafe.ts"

cat > src/ordered.ts <<'TS'
// eslint-disable-next-line import/order -- has to load first
import tracer from './tracer';
import express from 'express';
export default [tracer, express];
TS
expect_untouched "$repo/src/ordered.ts"

cat > src/ordered-config.ts <<'TS'
/* eslint no-debugger: "error", import/order: "off" */
import tracer from './tracer';
import express from 'express';
export default [tracer, express];
TS
expect_untouched "$repo/src/ordered-config.ts"

cat > src/ordered.js <<'JS'
const tracer = require('./tracer').init();
const express = require('express');
module.exports = [tracer, express];
JS
expect_untouched "$repo/src/ordered.js"

printf "const near = require('./near');\nconst zed = require('zed');\nmodule.exports = [near, zed];\n" > src/plain.js
expect_quiet "$repo/src/plain.js"
[[ "$(head -1 src/plain.js)" = *"'zed'"* ]] || fail 'plain requires not sorted' "$(cat src/plain.js)"
echo 'Fixes that would change behaviour are left out'

# --- What can't be fixed is reported -------------------------------------
echo 'export const _secret = 1;' > src/name.ts
output=$(run_hook "$repo/src/name.ts")
[[ "$output" = *"$repo/src/name.ts"*'no-underscore-dangle'* ]] || fail 'issue not reported' "$output"
echo 'const broken: = 1;' > src/broken.ts
output=$(run_hook "$repo/src/broken.ts")
[[ "$output" = *'Unexpected token'* ]] || fail 'syntax error not reported' "$output"

cat > src/radix.ts <<'TS'
export const redundant = parseInt('1', 10);
export const member = Number.parseInt('1', 10);
export const plain = parseInt('1');
export const octal = parseInt('1', 8);
export function local(parseInt: (text: string, base: number) => number): number {
  return parseInt('1', 10);
}
TS
output=$(run_hook "$repo/src/radix.ts")
[ "$(grep -o 'radix.ts:[0-9]*' <<<"$output")" = $'radix.ts:1\nradix.ts:2' ] ||
  fail 'expected only the redundant radixes to be reported' "$output"
expect_line src/radix.ts "redundant = parseInt('1', 10);"

# --- The type-aware promise rule -----------------------------------------
cat > src/promise.tsx <<'TSX'
declare function save(): Promise<boolean>;
export const button = <button onClick={async () => { await save(); }} />;
if (save()) {
  throw new Error('always true');
}
TSX
# TypeScript 7 rejects this config, so the rule can't run.
echo '{"compilerOptions": {"baseUrl": "."}}' > tsconfig.json
output=$(run_hook "$repo/src/promise.tsx")
[[ "$output" = *'no-misused-promises'*'tsconfig'* ]] || fail 'skipped promise rule not reported' "$output"
expect_quiet "$repo/src/promise.tsx"
# Each project gets its own notice, also when the tsconfig is next to the file.
for app in one two; do
  mkdir "$app"
  cp tsconfig.json src/promise.tsx "$app"
  output=$(run_hook "$repo/$app/promise.tsx")
  [[ "$output" = *"$repo/$app/tsconfig.json"* ]] || fail "skipped promise rule not reported in $app" "$output"
done
echo '{"compilerOptions": {"strict": true}}' > tsconfig.json
output=$(run_hook "$repo/src/promise.tsx")
[ "$(grep -c 'no-misused-promises' <<<"$output")" = 1 ] && [[ "$output" = *'promise.tsx:3:5'* ]] ||
  fail 'expected only the promise condition to be reported' "$output"
echo 'Remaining issues are reported to the agent'

# --- Files and repos to leave alone --------------------------------------
echo "$unstyled" | tee dist/built.js node_modules/dep/index.js src/notes.md > /dev/null
expect_untouched "$repo/dist/built.js"
expect_untouched "$repo/node_modules/dep/index.js"
expect_untouched "$repo/src/notes.md"
for file in src/lib.min.js src/lib-min.js src/lib.min.ts; do
  echo "$unstyled" > "$file"
  expect_untouched "$repo/$file"
done
expect_quiet "$repo/src/missing.js"

mkdir -p "$XDG_CONFIG_HOME/agent-toolkit"
settings="$XDG_CONFIG_HOME/agent-toolkit/coding-style.local.json"
echo "$unstyled" > src/off.js
echo '{"repos": {"acme/web": {"enabled": false}}}' > "$settings"
expect_untouched "$repo/src/off.js"
jq -n --arg root "$repo" '{repos: {($root): {enabled: false}}}' > "$settings"
expect_untouched "$repo/src/off.js"
echo '{"repos": {"acme/web": ' > "$settings"
output=$(run_hook "$repo/src/off.js")
[[ "$output" = *"$settings"* ]] || fail 'broken settings file not reported' "$output"
expect_line src/off.js "$unstyled"
echo '{"repos": {"acme/other": {"enabled": false}}}' > "$settings"
expect_quiet "$repo/src/off.js"
expect_line src/off.js "$styled"
echo 'Ignored files and switched-off repos are left alone'

# --- The repo's own setup doesn't matter ---------------------------------
echo '{"rules": {"no-debugger": "error"}, "ignorePatterns": ["**"]}' > .oxlintrc.json
echo '**' > src/.eslintignore
printf 'debugger;\n%s\n' "$unstyled" > src/own.js
expect_quiet "$repo/src/own.js"
expect_line src/own.js "$styled"
rm src/.eslintignore
ln -s "$repo" "$scratch/link"
echo "$unstyled" > src/linked.js
expect_quiet "$scratch/link/src/linked.js"
expect_line src/linked.js "$styled"
echo 'The repo linter config and symlinked paths make no difference'

# --- Formatting, in repos without a formatter ----------------------------
new_repo() {
  git init -q "$1"
  cd "$1"
  mkdir src
}

commit_all() {
  git add .
  git -c user.name=Test -c user.email=test@example.com -c commit.gpgsign=false \
    -c core.hooksPath=/dev/null commit -q -m test
}

expect_content() {
  [ "$(cat "$1")" = "$2" ] || fail "unexpected content in $1" "$(cat "$1")"
}

messy='export const pick = (o) => o.a+"b"'
formatted="export const pick = (o) => {
    return o.a + 'b';
};"

new_repo "$scratch/plain"
echo "$formatted" > src/tidy.js
printf 'export const   spaced = 1;\n' > src/old.js
commit_all
echo "$messy" > src/added.ts
expect_quiet "$PWD/src/added.ts"
expect_content src/added.ts "$formatted"
expect_untouched "$PWD/src/added.ts"

# A committed file that was already formatted stays formatted.
echo "${messy/pick/other}" >> src/tidy.js
expect_quiet "$PWD/src/tidy.js"
expect_line src/tidy.js "    return o.a + 'b';"
! grep -q '+"b"' src/tidy.js || fail 'formatted file not kept formatted' "$(cat src/tidy.js)"

# One that wasn't only gets the lint fixes, not a rewrite of every line.
echo "$unstyled" >> src/old.js
expect_quiet "$PWD/src/old.js"
expect_content src/old.js "export const   spaced = 1;
export const inc = (x) => {return x + 1};"

# Reported lines are the lines after formatting.
echo "$messy; export const _secret = 1" > src/lines.js
output=$(run_hook "$PWD/src/lines.js")
line=$(grep -n _secret src/lines.js | cut -d: -f1)
[ "$line" -gt 1 ] && [[ "$output" = *"lines.js:$line:"* ]] || fail 'wrong line reported' "$output"

echo 'const   broken: = 1;' > src/broken.ts
output=$(run_hook "$PWD/src/broken.ts")
[[ "$output" = *'Unexpected token'* ]] || fail 'syntax error not reported' "$output"
expect_content src/broken.ts 'const   broken: = 1;'

# The text in templates is part of what the code produces.
# shellcheck disable=SC2016 # JavaScript's, not the shell's.
template='export const page = html`<p>Hi   ${name},</p>
Thanks`;'
echo "$template" > src/template.js
expect_quiet "$PWD/src/template.js"
expect_content src/template.js "$template"

# A raw NUL byte survives.
printf "export const nul = 'a\\0b'\n" > src/nul.js
expect_quiet "$PWD/src/nul.js"
[ "$(tr -d -c '\0' < src/nul.js | wc -c | tr -d ' ')" = 1 ] || fail 'NUL byte lost'
expect_line src/nul.js "b';"

# A renamed file is still the old file.
git mv src/old.js src/renamed.js
expect_untouched "$PWD/src/renamed.js"

# So is one that a Codex patch moved.
printf 'export const   spaced = 1;\n' > src/moved.js
jq -n --arg path "$PWD/src/moved.js" '{tool_name: "apply_patch",
  tool_input: {command: "*** Update File: src/gone.js\n*** Move to: src/moved.js\n"},
  tool_response: "Success. Updated the following files:\nM \($path)\n"}' | bash "$hook"
expect_content src/moved.js 'export const   spaced = 1;'

# Without history, only what the agent wrote itself counts as new.
for kind in no-commits no-repo; do
  mkdir -p "$scratch/$kind"
  [ "$kind" = no-repo ] || git init -q "$scratch/$kind"
  file="$scratch/$kind/a.js"
  lint_only='export const   pick = (o) => {return o.a+"b"};'
  echo 'export const   pick = (o) => o.a+"b";' > "$file"
  expect_quiet "$file"
  expect_content "$file" "$lint_only"
  expect_quiet "$file" '{"originalFile": "const   a = 1;\n"}'
  expect_content "$file" "$lint_only"
  expect_quiet "$file" '{"originalFile": "const a = 1;\n"}'
  expect_content "$file" "$formatted"
  echo "$messy" > "$file"
  expect_quiet "$file" '{"type": "create", "originalFile": null}'
  expect_content "$file" "$formatted"
  echo "$messy" > "$file"
  echo "$messy" > "$scratch/$kind/b.js"
  jq -n --arg dir "$scratch/$kind" '{tool_name: "apply_patch", tool_response:
    "Success. Updated the following files:\nA \($dir)/a.js\nM \($dir)/b.js\n"}' | bash "$hook"
  expect_content "$file" "$formatted"
  expect_content "$scratch/$kind/b.js" 'export const pick = (o) => {return o.a+"b"}'
done

# The project's indentation wins over ours.
printf 'root = true\n[*]\nindent_size = 2\n' > .editorconfig
echo "$messy" > src/indent.js
expect_quiet "$PWD/src/indent.js"
expect_line src/indent.js "  return o.a + 'b';"
! grep -q '^    ' src/indent.js || fail '.editorconfig ignored' "$(cat src/indent.js)"
# Unless it's for other files.
printf 'root = true\n[*.{md,json}]\nindent_size = 2\n[*.py]\nindent_size = 8\n' > .editorconfig
echo "$messy" > src/indent.js
expect_quiet "$PWD/src/indent.js"
expect_content src/indent.js "$formatted"
printf '[*.{js,ts}]\nindent_size = 3\n' > .editorconfig
echo "$messy" > src/indent.js
expect_quiet "$PWD/src/indent.js"
expect_line src/indent.js "   return o.a + 'b';"
! grep -q '^    ' src/indent.js || fail '.editorconfig section ignored' "$(cat src/indent.js)"
rm .editorconfig
echo 'New and already formatted files are formatted'

# --- Formatting is left to a project's own formatter ---------------------
for own in .prettierrc.json prettier.config.mjs .oxfmtrc.json biome.json dprint.json; do
  echo '{}' > "$own"
  echo "$unstyled" > src/own.js
  expect_quiet "$PWD/src/own.js"
  expect_content src/own.js "export const inc = (x) => {return x + 1};"
  rm "$own"
done
for manifest in '{"devDependencies": {"prettier": "3"}}' '{"dependencies": {"@biomejs/biome": "2"}}' '{"prettier": {}}'; do
  echo "$manifest" > package.json
  echo "$unstyled" > src/own.js
  expect_quiet "$PWD/src/own.js"
  expect_content src/own.js "export const inc = (x) => {return x + 1};"
done
echo '{"devDependencies": {"typescript": "6"}}' > package.json
expect_quiet "$PWD/src/own.js"
expect_line src/own.js '    return x + 1;'
echo 'Projects with their own formatter keep it'
cd "$repo"

# --- Codex patches -------------------------------------------------------
echo "$unstyled" > 'src/added file.ts'
echo 'export const _moved = 1;' > src/modified.jsx
echo "$unstyled" > src/unlisted.js
response=$'Exit code: 0\nOutput:\nSuccess. Updated the following files:\nA src/added file.ts\nM src/modified.jsx\nD src/deleted.js\nM src/notes.md\n'
output=$(jq -n --arg response "$response" '{tool_name: "apply_patch", tool_response: $response}' | bash "$hook")
jq -e '.hookSpecificOutput.additionalContext | contains("modified.jsx")' <<<"$output" >/dev/null
expect_line 'src/added file.ts' "$styled"
expect_line src/unlisted.js "$unstyled"
output=$(jq -n '{tool_name: "apply_patch", tool_response: "Exit code: 1\nM src/modified.jsx"}' | bash "$hook")
[ -z "$output" ] || fail 'failed patch was linted' "$output"
echo 'Codex patches lint only the files they changed'
