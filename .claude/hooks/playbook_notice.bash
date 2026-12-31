#!/usr/bin/env bash
# Names the version of the coordinator playbook this plugin carries, for a session with no checkout; run by
# locate_checkout.bash --notice UserPromptSubmit. The version is the first 12 hex digits of the shipped files' sha256.
# Every prompt gets the line, because a session's summary or a new container can lose what it read; the state file
# only adds NEW VERSION, once per change. Silent when the plugin carries no playbook. Exits 0 on every path.

export LC_ALL=C
set -o pipefail
root="$(cd -P -- "${BASH_SOURCE[0]%/*}/../coordinator" 2>/dev/null && pwd -P)" || exit 0
[ -f "$root/coordinator.yaml" ] || exit 0
case "$root" in *[!\ -~]* | *[\"\\]*) exit 0 ;; esac
sha() {
    if command -v sha256sum >/dev/null; then
        sha256sum
    else
        python3 -c 'import hashlib, sys; print(hashlib.sha256(sys.stdin.buffer.read()).hexdigest())'
    fi 2>/dev/null
}
version="$(cat -- "$root"/*.yaml 2>/dev/null | sha)" || exit 0
version="${version:0:12}"
[[ "$version" =~ ^[0-9a-f]{12}$ ]] || exit 0

state="${HOME:-/nonexistent}/.claude/coordinator-playbook-version"
label="version"
if [ "$(cat -- "$state" 2>/dev/null)" != "$version" ]; then
    label="NEW VERSION"
    printf '%s\n' "$version" 2>/dev/null >"$state" || :
fi
printf '%s\n' '{"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": "[playbook] '"$label $version: $root"'/coordinator.yaml. If you coordinate a workspace and this is not the version you last read, or you cannot tell, read that file before you start a worker, make a ruling or call a halt. Any other session ignores this line."}}'
exit 0
