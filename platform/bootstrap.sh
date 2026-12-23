#!/bin/sh
# Use the bundled interpreter first. Terminal/Finder may have a shorter PATH.
set -eu
base=$(CDPATH= cd -P "$(dirname "$0")/.." && pwd -P)
cd "$base"
umask 077
if [ -z "${SSL_CERT_FILE+x}" ]; then
    for ca in /etc/ssl/certs/ca-certificates.crt /etc/ssl/cert.pem /etc/pki/tls/certs/ca-bundle.crt /etc/ssl/ca-bundle.pem /etc/pki/ca-trust/extracted/pem/tls-ca-bundle.pem "$base"/runtime/python/lib/python*/site-packages/pip/_vendor/certifi/cacert.pem; do
        if [ -r "$ca" ] && [ -s "$ca" ]; then
            export SSL_CERT_FILE="$ca"
            break
        fi
    done
fi
for py in "$base/runtime/python/bin/python3" python3 /opt/homebrew/bin/python3 /usr/local/bin/python3 python3.15 python3.14 python3.13 python3.12 python3.11; do
    if "$py" -I -B -c 'import sys, sqlite3, ssl; from hashlib import scrypt; sys.exit(sys.version_info < (3,11))' >/dev/null 2>&1; then
        exec "$py" -I -B "$base/platform/launcher.py" "$@"
    fi
done
printf '%s\n' '未找到支持 SQLite、SSL、scrypt 的 Python 3.11 或更新版本。请使用匹配本机架构的完整包，或先安装 Python 3.11+。' >&2
exit 1
