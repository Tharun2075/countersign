#!/usr/bin/env bash
# Secret scan (pre-commit, `make verify`, CI): files holding a Meko token, an Anthropic key, an AWS access key id,
# a presigned S3 signature/credential or the AMP password. Prints only counts and file names, never a value.
# Exit 1 on any hit; every FAIL line ends with "Fix: <exact change>".
set -u
cd "$(git rev-parse --show-toplevel)"
self=tools/secret_grep.sh
list=$(mktemp); chmod 600 "$list"; pat=$(mktemp); chmod 600 "$pat"; trap 'rm -f "$list" "$pat"' EXIT
git ls-files -z -co --exclude-standard | grep -zv -e "^$self\$" -e '^\.venv/' > "$list"
fails=0
scan() {  # scan <label> <grep -E pattern> <fix>
  local hits
  hits=$(xargs -0 grep -lE -e "$2" < "$list" 2>/dev/null)
  if [ -n "$hits" ]; then
    fails=$((fails + 1))
    echo "FAIL $1: $(echo "$hits" | wc -l | tr -d ' ') file(s): $(echo $hits)"
    echo "  Fix: $3"
  else
    echo "ok   $1"
  fi
}
scan "Meko token (mko_tkn_)" 'mko_tkn_' \
  "delete the token from those files and load it with secret-get meko-contextcon (env MEKO_API_KEY), then rotate it"
scan "Anthropic key (sk-ant-)" 'sk-ant-' \
  "delete the key from those files and load it from the environment (ANTHROPIC_API_KEY), then rotate it"
scan "AWS access key id (AKIA...)" 'AKIA[0-9A-Z]{16}' \
  "replace the key id with <masked> (countersign/meko/transport.py _scrub does this at record time), then rotate the AWS key"
scan "presigned X-Amz-Signature" 'X-Amz-Signature(=|"?: ?")[0-9a-fA-F]{16}' \
  "replace the signature value with <masked> (countersign/meko/transport.py _scrub does this at record time)"
scan "presigned X-Amz-Credential" 'X-Amz-Credential(=|"?: ?")(AKIA|ASIA)' \
  "replace the credential value with <masked> (countersign/meko/transport.py _scrub does this at record time)"
amp=""
command -v secret-get >/dev/null 2>&1 && amp=$(secret-get meko-contextcon-amp 2>/dev/null || true)
if [ -n "$amp" ]; then
  # pattern goes in through a 0600 temp file, never argv, so it cannot show up in ps
  printf '%s\n' "$amp" > "$pat"
  hits=$(xargs -0 grep -l -F -f "$pat" < "$list" 2>/dev/null)
  if [ -n "$hits" ]; then
    fails=$((fails + 1)); echo "FAIL AMP password: $(echo $hits)"
    echo "  Fix: remove the password from those files (use GB_DB_URL from secret-get at run time), then rotate it"
  else
    echo "ok   AMP password"
  fi
else
  echo "note: AMP password not available here; checked token patterns only"
fi
unset amp
echo "secret scan: $fails pattern(s) with hits"
[ "$fails" = 0 ]
