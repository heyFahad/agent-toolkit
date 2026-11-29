#!/bin/bash
# Tests for pr-chain-reminders.sh, the PostToolUse hook that tells the agent
# what comes next after it opens PRs or marks one ready.
# Run: bash plugins/git-workflow/hooks/tests/pr-chain-reminders.test.sh
set -uo pipefail
unset GIT_DIR GIT_WORK_TREE GIT_INDEX_FILE GIT_COMMON_DIR GIT_OBJECT_DIRECTORY GIT_PREFIX
export GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1

HERE=$(cd "$(dirname "$0")" && pwd)
HOOK="$HERE/../pr-chain-reminders.sh"
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT
# Two PATHs: one with a devstack, one without. Both keep jq and the basics.
mkdir -p "$TMP/with" "$TMP/without"
for t in jq awk grep sed tr cat; do
  p=$(command -v "$t") && ln -s "$p" "$TMP/with/$t" && ln -s "$p" "$TMP/without/$t"
done
printf '#!/bin/sh\n' >"$TMP/with/devstack"
chmod +x "$TMP/with/devstack"

pass=0 fail=0
check() {
  if [ "$2" = "$3" ]; then
    pass=$((pass + 1))
  else
    fail=$((fail + 1))
    echo "FAIL: $1"
    echo "      expected: $2"
    echo "      actual:   $3"
  fi
}

# remind CMD [with|without]: the additionalContext, or "none".
remind() {
  local out
  out=$(jq -n --arg c "$1" '{hook_event_name: "PostToolUse", cwd: "/", tool_input: {command: $c}}' |
    PATH="$TMP/${2:-without}" /bin/bash "$HOOK")
  if [ -z "$out" ]; then
    echo none
  else
    printf '%s' "$out" | jq -r 'if .hookSpecificOutput.hookEventName == "PostToolUse" then .hookSpecificOutput.additionalContext else "bad event" end'
  fi
}

CHECK_PR="Once every PR for this change is open (the main PR and its pre-prod PR, or the stack's PRs), run the check-pr skill on them. Don't stop to ask the user first."
DEVSTACK="Next: if that was the pre-prod PR the user just approved, run devstack down (it stops every running service), then the branch-cleanup skill. Otherwise, run only the branch-cleanup skill once every PR is clean."
CLEANUP="Next: run the branch-cleanup skill."

check "gh pr create" "$CHECK_PR" "$(remind 'gh pr create --draft --base main --fill')"
check "gh pr new after cd" "$CHECK_PR" "$(remind 'cd repo && gh pr new --draft')"
check "gh stack submit" "$CHECK_PR" "$(remind 'gh stack submit')"
check "gh pr ready with devstack" "$DEVSTACK" "$(remind 'gh pr ready 7' with)"
check "gh pr ready without devstack" "$CLEANUP" "$(remind 'gh pr ready 7')"
check "both in one call" "$CHECK_PR"$'\n'"$CLEANUP" "$(remind 'gh pr create --draft --fill && gh pr ready 8')"
check "gh pr -R before ready" "$CLEANUP" "$(remind 'gh pr -R o/r ready 7')"
check "gh pr ready; echo" "$CLEANUP" "$(remind 'gh pr ready;echo done')"
check "gh pr ready --undo" none "$(remind 'gh pr ready 7 --undo')"
check "git status" none "$(remind 'git status')"
check "echo gh pr create" none "$(remind 'echo gh pr create')"
check "gh pr view" none "$(remind 'gh pr view 7')"

codex_hook() {
  jq -n --arg event "$1" --arg command "$2" --arg response "${3:-}" \
    '{hook_event_name: $event, tool_input: {command: $command}, tool_response: $response}' |
    PATH="$TMP/without" /bin/bash "$HOOK" --codex
}

# Run the actual rewritten command with a gh fixture, then send its output to
# the post hook. A failure may print normal-looking text before exiting.
cat >"$TMP/gh" <<'SH'
#!/bin/bash
printf '%s\n' 'https://github.com/o/r/pull/7'
exit "${GH_FIXTURE_STATUS:-0}"
SH
chmod +x "$TMP/gh"
for verb in 'pr create --draft --title "Fix (CI); & tests #7"' 'pr new --draft' 'stack submit --auto' 'pr ready 7'; do
  cmd="$TMP/gh $verb"
  prepare=$(codex_hook PreToolUse "$cmd")
  check "Codex rewrites $verb" allow "$(jq -r '.hookSpecificOutput.permissionDecision' <<<"$prepare")"
  updated=$(jq -r '.hookSpecificOutput.updatedInput.command' <<<"$prepare")
  case "$updated" in
    "$cmd && printf "*) check "Codex keeps gh at the top level for $verb" true true ;;
    *) check "Codex keeps gh at the top level for $verb" "$cmd && printf …" "$updated" ;;
  esac
  expected=$CHECK_PR
  if [ "$verb" = 'pr ready 7' ]; then
    expected=$CLEANUP
  fi
  out=$(bash -c "$updated")
  check "Codex success preserves status for $verb" 0 "$?"
  check "Codex reminds on successful $verb" "$expected" \
    "$(codex_hook PostToolUse "$updated" "$out" | jq -r '.hookSpecificOutput.additionalContext')"
  out=$(GH_FIXTURE_STATUS=1 bash -c "$updated")
  check "Codex failure preserves status for $verb" 1 "$?"
  check "Codex skips reminder on failed $verb" "" "$(codex_hook PostToolUse "$updated" "$out")"
done
for cmd in 'gh pr create || true' 'gh pr ready 7 &' 'gh pr ready 7 | cat' 'gh pr ready 7 --undo' 'gh pr ready 7 # note' \
  'gh pr create --help' 'gh pr view --jq "thing; gh pr create"' 'false && gh pr ready 7'; do
  check "Codex leaves $cmd alone" "" "$(codex_hook PreToolUse "$cmd")"
done

echo "$pass passed, $fail failed"
[ "$fail" -eq 0 ]
