#!/bin/sh
exec /bin/sh "$(dirname "$0")/bootstrap.sh" uninstall "$@"
