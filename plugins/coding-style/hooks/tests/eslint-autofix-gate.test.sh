#!/bin/bash
set -euo pipefail

hook="$(cd "$(dirname "$0")/.." && pwd)/eslint-autofix-gate.sh"
# The real path: ESLint ignores files it is given through a symlink like /var.
scratch=$(cd "$(mktemp -d)" && pwd -P)
trap 'rm -rf "$scratch"' EXIT
cd "$scratch"

mkdir bin src
touch 'src/added file.ts' src/modified.jsx src/deleted.js src/ignored.md
export LINT_LOG="$scratch/linted"
export PATH="$scratch/bin:$PATH"
cat > bin/npx <<'MOCK'
#!/bin/bash
[ "$3" != --version ] || exit 0
printf '%s\n' "${@: -1}" >> "$LINT_LOG"
echo 'Example lint issue'
exit 1
MOCK
chmod +x bin/npx

response=$'Exit code: 0\nOutput:\nSuccess. Updated the following files:\nA src/added file.ts\nM src/modified.jsx\nD src/deleted.js\nM src/ignored.md\n'
output=$(jq -n --arg response "$response" '{tool_name: "apply_patch", tool_response: $response}' | bash "$hook")
jq -e '.hookSpecificOutput.additionalContext | contains("Example lint issue")' <<<"$output" >/dev/null
expected=$(printf '%s\n' "$PWD/src/added file.ts" "$PWD/src/modified.jsx")
[ "$(cat "$LINT_LOG")" = "$expected" ]

: > "$LINT_LOG"
output=$(jq -n '{tool_name: "apply_patch", tool_response: "Exit code: 1\nM src/modified.jsx"}' | bash "$hook")
[ -z "$output" ] && [ ! -s "$LINT_LOG" ]

output=$(jq -n --arg path "$PWD/src/modified.jsx" '{tool_name: "Edit", tool_input: {file_path: $path}}' | bash "$hook")
[[ "$output" = *"Example lint issue"* ]]
[ "$(cat "$LINT_LOG")" = "$PWD/src/modified.jsx" ]

echo 'ESLint hook passed for Claude Code edits and Codex patches'

# ESLint runs from the edited project even when its config is in a plugin cache.
mkdir -p node_modules/eslint-plugin-import
printf 'module.exports = { rules: {} };\n' > node_modules/eslint-plugin-import/index.js
config="$(cd "$(dirname "$hook")/.." && pwd)/eslint.config.js"
node - "$config" <<'JS'
const assert = require('node:assert/strict');
const config = require(process.argv[2]);
assert(config.some(entry => entry.rules?.['import/order']), 'project-local import plugin was not loaded');
JS
echo 'ESLint config resolved dependencies from the edited project'

# The remaining cases run the real ESLint. npm's linked strategy lays out
# node_modules like pnpm does: only direct dependencies are at the top level.
export PATH="${PATH#"$scratch/bin:"}"
rm -r node_modules # the stub import plugin above

make_project() {
  mkdir -p "$1/src"
  (
    cd "$1"
    echo '{"private": true}' > package.json
    echo '{"compilerOptions": {"strict": true, "jsx": "preserve"}, "include": ["src"]}' > tsconfig.json
    npm install --install-strategy=linked --no-audit --no-fund --loglevel=error "${@:2}" >/dev/null
  )
}

run_hook() {
  jq -n --arg path "$1" '{tool_name: "Edit", tool_input: {file_path: $path}}' | bash "$hook"
}

fail() {
  printf 'FAIL: %s\n' "$@" >&2
  exit 1
}

# TypeScript with an unbraced if and an implicit return, plus a disable comment
# for a rule that only the project's own config turns on.
write_unstyled() {
  cat > "$1" <<'TS'
// eslint-disable-next-line @typescript-eslint/no-explicit-any
export const label = (value: any): string => String(value);
export function sign(value: number): number {
  if (value < 0) return -1;
  return 1;
}
const settings: any = { mode: 'dark', size: 1 };
export const mode: string = settings.mode;
export const size = settings.size;
TS
}

expect_styled() {
  local output
  write_unstyled "$1"
  output=$(run_hook "$1")
  [ -z "$output" ] || fail "unexpected issues in $1" "$output"
  grep -q 'if (value < 0) {' "$1" || fail "no braces added in $1"
  grep -q 'return String(value)' "$1" || fail "no arrow function block body in $1"
  grep -q 'eslint-disable-next-line' "$1" || fail "disable comment removed from $1"
  grep -q 'const mode: string = settings.mode;' "$1" || fail "type annotation removed from $1"
  grep -q 'const {size} = settings;' "$1" || fail "no destructuring in $1"
}

make_project "$scratch/direct" eslint@10 typescript@6 @typescript-eslint/parser@8 @typescript-eslint/eslint-plugin@8 &
direct_install=$!
make_project "$scratch/umbrella" eslint@10 typescript@6 typescript-eslint@8
wait "$direct_install"
# An ESLint 8 that predates string values for reportUnusedDisableDirectives, and
# a typescript-eslint that ignores projectService.
make_project "$scratch/legacy" eslint@8.50.0 typescript@5.1 @typescript-eslint/parser@5 @typescript-eslint/eslint-plugin@5
[ ! -e "$scratch/umbrella/node_modules/@typescript-eslint" ] || fail 'the layout is not pnpm-style'

for project in direct umbrella; do
  expect_styled "$scratch/$project/src/plain.ts"
  expect_styled "$scratch/$project/src/component.tsx"
  # No tsconfig covers this file, so it has no type information.
  expect_styled "$scratch/$project/outside.tsx"

  file="$scratch/$project/src/promises.tsx"
  cat > "$file" <<'TSX'
declare function save(): Promise<boolean>;
declare function Button(props: { onClick: () => void }): null;
export const button = <Button onClick={async () => { await save(); }} />;
if (save()) {
  throw new Error('always true');
}
TSX
  output=$(run_hook "$file")
  [ "$(grep -c 'no-misused-promises' <<<"$output")" = 1 ] && [[ "$output" = *'4:5 '* ]] ||
    fail "expected only the promise condition to be reported in $file" "$output"
  echo "ESLint style rules applied to .ts and .tsx files ($project packages)"
done

expect_styled "$scratch/legacy/src/plain.ts"
expect_styled "$scratch/legacy/src/component.tsx"
echo 'ESLint style rules applied with older ESLint and typescript-eslint versions'

for file in "$scratch/umbrella/src/view.js" "$scratch/umbrella/src/view.jsx"; do
  cat > "$file" <<'JSX'
export const Title = (props) => <h1>{props.text}</h1>;
export function sign(value) {
  if (value < 0) return -1;
  return 1;
}
JSX
  output=$(run_hook "$file")
  [ -z "$output" ] || fail "unexpected issues in $file" "$output"
  grep -q 'if (value < 0) {' "$file" || fail "no braces added in $file"
  grep -q 'return <h1>' "$file" || fail "no arrow function block body in $file"
done
echo 'ESLint style rules applied to .js and .jsx files that contain JSX'

file="$scratch/umbrella/src/broken.tsx"
echo 'const broken: = 1;' > "$file"
output=$(run_hook "$file")
[[ "$output" = *'Parsing error'* ]] || fail 'syntax error not reported' "$output"
echo 'ESLint hook still reports syntax errors in TypeScript files'
