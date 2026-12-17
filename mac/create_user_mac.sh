#!/bin/bash
# mac/create_user_mac.sh USERNAME ROLE [Display Name]      ROLE = admin | editor | approver   (asks for the password)
cd "$(dirname "$0")/.." || exit 1
[ $# -ge 2 ] || { echo "usage: mac/create_user_mac.sh USERNAME admin|editor|approver [Display Name]"; exit 1; }
set -a; . ./.env.mac; set +a
cd backend && .venv/bin/python -m app.cli create-user "$@"
