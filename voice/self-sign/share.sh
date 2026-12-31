#!/usr/bin/env bash

set -uox pipefail

# assumes mkcert installed on host

SCRIPT_DIR="$(dirname "$(realpath "${BASH_SOURCE[0]}")")"
CERT_NAME="rootCA.pem"
SOCK="/tmp/cm-%C"
OK=false
RET=0

cleanup() {
	local ret=$1
	# the exit below would run this a second time
	trap - EXIT SIGINT SIGTERM SIGQUIT
	ssh -o ControlPath="$SOCK" -O exit "$SSH_TARGET" 2>/dev/null
	# interrupted, or exited early while RET was still 0
	if [[ "$OK" != true && $ret -eq 0 ]]; then
		ret=1
	fi
	exit "$ret"
}

usage() {
	echo "Usage: $(basename "$0") <SSH_TARGET>" 2>&1
}

ARGC=1
if [[ $# -ne $ARGC ]]; then
	usage
	exit 1
fi

trap 'cleanup "$RET"' EXIT SIGINT SIGTERM SIGQUIT

SSH_TARGET="$1"

SRC_CAROOT="$(mkcert -CAROOT)"
SRC_CERT="$SRC_CAROOT/$CERT_NAME"
if [[ ! -e "$SRC_CERT" ]]; then
	echo "ERROR: no SRC_CERT: $SRC_CERT"
	exit 1
fi

# open a control ssh conn to maintain the conn for multiple ssh calls
ssh -o ControlMaster=yes -o ControlPath="${SOCK}" -o ControlPersist=60 -fN "${SSH_TARGET}"
RET=$?
if [[ $RET -ne 0 ]]; then
	echo "ERROR: unable to ssh to SSH_TARGET: $SSH_TARGET"
	exit $RET
fi

ssh -o ControlPath="$SOCK" "$SSH_TARGET" command -v mkcert
RET=$?
if [[ $RET -ne 0 ]]; then
	echo "ERROR: mkcert not installed on SSH_TARGET ($SSH_TARGET)"
	exit $RET
fi

DST_CAROOT="$(ssh -o ControlPath="$SOCK" "$SSH_TARGET" mkcert -CAROOT)"
RET=$?
if [[ $RET -ne 0 ]]; then
	echo "ERROR: mkcert -CAROOT failed on SSH_TARGET ($SSH_TARGET)"
	exit $RET
fi
if [[ -z "$DST_CAROOT" ]]; then
	echo "ERROR: CAROOT not set on SSH_TARGET ($SSH_TARGET)"
	exit 1
fi

DST_CAROOT_SHARE="$DST_CAROOT/voice"
ssh -o ControlPath="$SOCK" "$SSH_TARGET" mkdir -p "$DST_CAROOT_SHARE"
RET=$?
if [[ $RET -ne 0 ]]; then
	echo "ERROR: failed to \`mkdir -p $DST_CAROOT_SHARE\` on SSH_TARGET ($SSH_TARGET)"
	exit $RET
fi

DST_CERT="$DST_CAROOT_SHARE/$CERT_NAME"
ssh -o ControlPath="$SOCK" "$SSH_TARGET" test ! -e "$DST_CERT"
RET=$?
if [[ $RET -ne 0 ]]; then
	echo "ERROR: DST_CERT ($DST_CERT) already exists on SSH_TARGET ($SSH_TARGET)"
	exit $RET
fi

# precond satisfied: install share CA
scp -o ControlPath="$SOCK" "$SRC_CERT" "$SSH_TARGET:$DST_CERT"
RET=$?
if [[ $RET -ne 0 ]]; then
	echo "ERROR: failed to install DST_CERT ($DST_CERT) on SSH_TARGET ($SSH_TARGET)"
	exit $RET
fi

# expands from our variables: CAROOT on SSH_TARGET == our DST_CAROOT_SHARE
# expansion
ssh -o ControlPath="$SOCK" "$SSH_TARGET" CAROOT="$DST_CAROOT_SHARE" mkcert -install
RET=$?
if [[ $RET -ne 0 ]]; then
	echo "ERROR: failed to \`mkcert -install\` DST_CERT ($DST_CERT) on SSH_TARGET ($SSH_TARGET)"
	echo "WARNING: stale DST_CERT ($DST_CERT) now exists on SSH_TARGET ($SSH_TARGET)"
	exit $RET
fi

OK=true
echo "ok"
exit 0
