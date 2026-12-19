#!/usr/bin/env bash
# Tripwire, not a reader (rec-6287): refuses a Bash or Monitor payload whose text names a plain merge from a finite
# marker list and points at the gated command. Pure bash; no Python. Every pattern is quoted so a backslash is literal.

PAYLOAD="$(cat)"
BS='\'
NL=$'\n'
T="$PAYLOAD"
T="${T//"${BS}${BS}${BS}n"/}"
T="${T//"${BS}${NL}"/}"
T="${T//"${BS}${BS}"/}"
T="${T//"${BS}n"/;}"
T="${T//"${BS}r"/;}"
T="${T//"${BS}t"/ }"
T="${T//"${NL}"/;}"
T="${T//'"'/}"
T="${T//"'"/}"
T="${T//"${BS}"/}"
shopt -s nocasematch
M1='(^|[^a-z0-9_-])gh[[:space:]]([^;|&]*[[:space:]])?pr[[:space:]]([^;|&]*[[:space:]])?merge([^a-z0-9_-]|$)'
M2='pulls/[^[:space:]]*merge'
M3='mergepullrequest'
M4='enablepullrequestautomerge'
if [[ "$T" =~ $M1 || "$T" =~ $M2 || "$T" =~ $M3 || "$T" =~ $M4 ]]; then
    {
        echo "merge tripwire: this command names a plain GitHub merge. Merge with the gated command instead:"
        echo "  bin/venv-python -m scripts.session.merge_pr --pr N --sha <40-hex head> [--message-file PATH] [--auto]"
        echo "Text that only names these words goes through Read, Grep, Edit or Write, or a file."
        echo "HOOK-BLOCK v1 hook=merge_tripwire (rule HB-1)"
    } >&2
    exit 2
fi
exit 0
