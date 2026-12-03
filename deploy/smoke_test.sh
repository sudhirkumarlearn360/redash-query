#!/usr/bin/env bash
# Quick check after a deploy:  deploy/smoke_test.sh https://dash.example.com
set -u
URL="${1:?usage: smoke_test.sh https://your-domain}"
URL="${URL%/}"
fail=0
pass() { printf '  \033[32m✓\033[0m %s\n' "$1"; }
bad()  { printf '  \033[31m✗\033[0m %s\n' "$1"; fail=1; }

echo "Smoke test: $URL"
code=$(curl -s -o /tmp/sd_health.$$ -w '%{http_code}' "$URL/healthz")
if [ "$code" = 200 ] && grep -q '"ok": true' /tmp/sd_health.$$; then pass "/healthz is healthy"; else bad "/healthz returned $code: $(cat /tmp/sd_health.$$ 2>/dev/null)"; fi

headers=$(curl -s -D - -o /tmp/sd_login.$$ "$URL/login/")
echo "$headers" | head -1 | grep -q " 200" && pass "sign-in page loads" || bad "sign-in page: $(echo "$headers" | head -1)"
grep -q "Sign in to Simple Dash" /tmp/sd_login.$$ && pass "sign-in page content" || bad "sign-in page content missing"
for h in content-security-policy x-frame-options x-content-type-options referrer-policy; do
  echo "$headers" | grep -qi "^$h:" && pass "header $h" || bad "missing header $h"
done
case "$URL" in https://*)
  echo "$headers" | grep -qi "^strict-transport-security:" && pass "header strict-transport-security" || bad "missing HSTS header"
  redirect=$(curl -s -o /dev/null -w '%{http_code} %{redirect_url}' "http://${URL#https://}/login/")
  case "$redirect" in 30[178]\ https://*) pass "http redirects to https";; *) bad "http not redirected to https ($redirect)";; esac
esac

static=$(grep -o '/static/[^"]*\.css' /tmp/sd_login.$$ | head -1)
[ -z "$static" ] && static=$(grep -o '/static/[^"]*\.js' /tmp/sd_login.$$ | head -1)
if [ -n "$static" ]; then
  scode=$(curl -s -o /dev/null -w '%{http_code}' "$URL$static")
  [ "$scode" = 200 ] && pass "static files served ($static)" || bad "static file $static returned $scode"
fi
code=$(curl -s -o /dev/null -w '%{http_code}' "$URL/api/databases/")
[ "$code" = 401 ] && pass "API needs sign-in (401)" || bad "API without sign-in returned $code"

rm -f /tmp/sd_health.$$ /tmp/sd_login.$$
[ $fail = 0 ] && echo "All good." || { echo "Some checks failed."; exit 1; }
