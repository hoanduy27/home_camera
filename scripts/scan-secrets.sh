#!/usr/bin/env bash
# Credential-leak scan with betterleaks.
#
#   scripts/scan-secrets.sh            # files git would commit (tracked + untracked, not ignored)
#   scripts/scan-secrets.sh --history  # every commit in the local repository
#
# Exits non-zero when a leak is found. Findings are printed redacted.
set -euo pipefail

cd "$(git rev-parse --show-toplevel)"

if ! command -v betterleaks >/dev/null 2>&1; then
    echo "betterleaks not found on PATH — run 'task tools'" >&2
    exit 2
fi

common=(--no-banner --redact --log-level=warn)
[[ -f .betterleaksignore ]] && common+=(--ignore-file .betterleaksignore)

if [[ "${1:-}" == "--history" ]]; then
    if ! git rev-parse --verify --quiet HEAD >/dev/null; then
        echo "no commits yet — nothing to scan"
        exit 0
    fi
    betterleaks git . "${common[@]}"
    echo "secrets: no leaks in history"
    exit 0
fi

# Skip tracked files deleted in the working tree; betterleaks needs real paths.
mapfile -d '' files < <(
    git ls-files -z --cached --others --exclude-standard |
        while IFS= read -r -d '' f; do [[ -f "$f" ]] && printf '%s\0' "$f"; done
)
if ((${#files[@]} == 0)); then
    echo "no files to scan"
    exit 0
fi
betterleaks fs "${files[@]}" "${common[@]}"
echo "secrets: no leaks in ${#files[@]} files"
