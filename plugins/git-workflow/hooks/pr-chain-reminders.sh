#!/bin/bash
# PostToolUse hook (Bash): tells the agent what comes next in the PR chain,
# so it carries on instead of stopping for the user.
#
#   after gh pr create, gh pr new,   run check-pr once every PR for the
#   gh stack submit                  change is open
#   after gh pr ready (not --undo)   devstack down (when installed, and only
#                                    after the user's approval), then
#                                    branch-cleanup
#
# Claude Code sends failures to PostToolUseFailure. Codex also calls
# PostToolUse for failures and supplies stdout/stderr without the exit code.
# Its PreToolUse handler adds a success marker to standalone PR commands.
# Keep this bash 3.2 compatible: it runs under macOS's /bin/bash.
set -uo pipefail

HERE=${BASH_SOURCE[0]%/*}
INPUT=$(cat)
COMMAND=$(jq -r '.tool_input.command // ""' <<<"$INPUT")

# Fast path: almost no command opens or readies a PR.
printf '%s' "$COMMAND" | grep -qE '(create|new|submit|ready)' || exit 0

# shellcheck source-path=SCRIPTDIR source=lib/commands.sh
. "$HERE/lib/commands.sh"

pr_action() {
  local w
  hc_words "$1"
  [ "$i" -lt "${#words[@]}" ] && [ "${words[$i]##*/}" = gh ] || return 0
  hc_gh_command
  if [ "${2:-}" = --codex ]; then
    # Instrument direct gh invocations only. Wrappers may change the status.
    [ "$i" -eq 0 ] || return 0
    for w in "${words[@]:$gh_args}"; do
      case "$w" in -h | --help) return 0 ;; esac
    done
  fi
  case "$gh_sub" in
    "pr create" | "pr new" | "stack submit") echo opened ;;
    "pr ready")
      for w in "${words[@]:$gh_args}"; do [ "$w" != --undo ] || return 0; done
      echo readied
      ;;
  esac
}

OPENED=false READIED=false
single_command() {
  # A chain or pipeline can succeed even if its PR command failed.
  # An unquoted comment could swallow the appended marker.
  local pattern
  IFS= read -r pattern <<'REGEX'
^([^#;&|()\\"']|\\.|"([^"\\]|\\.)*"|'[^']*')+$
REGEX
  [[ $1 != *$'\n'* && $1 =~ $pattern ]]
}

if [ "${1:-}" = --codex ]; then
  MARKER=__agent_toolkit_pr_command_succeeded__
  event=$(jq -r '.hook_event_name' <<<"$INPUT")
  if [ "$event" = PreToolUse ]; then
    single_command "$COMMAND" || exit 0
    action=$(pr_action "$COMMAND" --codex)
    [ -n "$action" ] || exit 0
    # Keep gh as a top-level command so Codex can match its prefix rules.
    updated=$(printf '%s && printf %s %s' "$COMMAND" "'\n%s\n'" "'$MARKER:$action'")
    jq -n --arg command "$updated" '{hookSpecificOutput: {hookEventName: "PreToolUse",
      permissionDecision: "allow", updatedInput: {command: $command}}}'
    exit 0
  fi
  [ "$event" = PostToolUse ] || exit 0
  result=$(jq -r '.tool_response | strings | sub("\\r?\\n$"; "") | split("\n") | last' <<<"$INPUT")
  case "$result" in
    "$MARKER:opened") OPENED=true ;;
    "$MARKER:readied") READIED=true ;;
  esac
else
  while IFS= read -r seg; do
    action=$(pr_action "$seg")
    case "$action" in
      opened) OPENED=true ;;
      readied) READIED=true ;;
    esac
  done < <(hc_segments "$COMMAND")
fi

TEXT=""
add() { TEXT="${TEXT:+$TEXT$'\n'}$1"; }
[ "$OPENED" = false ] || add "Once every PR for this change is open (the main PR and its pre-prod PR, or the stack's PRs), run the check-pr skill on them. Don't stop to ask the user first."
if [ "$READIED" = true ]; then
  if command -v devstack >/dev/null 2>&1; then
    add "Next: if that was the pre-prod PR the user just approved, run devstack down (it stops every running service), then the branch-cleanup skill. Otherwise, run only the branch-cleanup skill once every PR is clean."
  else
    add "Next: run the branch-cleanup skill."
  fi
fi
[ -n "$TEXT" ] || exit 0
jq -n --arg t "$TEXT" '{hookSpecificOutput: {hookEventName: "PostToolUse", additionalContext: $t}}'
