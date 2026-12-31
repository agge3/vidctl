#!/usr/bin/env bash

SCRIPT_DIR="$(dirname "$(realpath "${BASH_SOURCE[0]}")")"

CLEAN=false
UPDATE=false

WEB_USER="voice"
WEB_GROUP="voice"
JANUS_USER="janus"

# mirrors server.go
SRV_DIR="/srv/voice"
WEB_DIR="${SRV_DIR}/www"
TLS_DIR="${SRV_DIR}"
TLS_KEY="voice.key"
TLS_CERT="voice.crt"
TLS_KEY_PATH="${TLS_DIR}/${TLS_KEY}"
TLS_CERT_PATH="${TLS_DIR}/${TLS_CERT}"

SERVER_BIN="server"
BIN_DIR="${SRV_DIR}"

# Build inputs and outputs.
BUILD_SCRIPT="${SCRIPT_DIR}/build.sh"
DIST_DIR="${SCRIPT_DIR}/dist"
KEY_SRC="${SCRIPT_DIR}/self-sign/voice.key"
CERT_SRC="${SCRIPT_DIR}/self-sign/voice.crt"

# openrc
RC_INIT_SRC="${SCRIPT_DIR}/openrc/init.d/voice"
RC_CONF_SRC="${SCRIPT_DIR}/openrc/conf.d/voice"
RC_SVC="voice"
RC_INIT_PATH="/etc/init.d/${RC_SVC}"
RC_CONF_PATH="/etc/conf.d/${RC_SVC}"

# SUDO_USER first, then whoever is actually running this (root).
BUILD_USER="${SUDO_USER:-$(id -un)}"

usage() {
	echo "Usage: $(basename "$0") [OPTION]..." 2>&1
	printf "  -h	give this help list\n"
	printf "  -c	clean everything installed by this script "
	printf "(NOTE: assumes installed by this script)\n"
	printf "  -u	update installed frontend\n"
}

clean_files() {
	if ! rm -rf "${SRV_DIR:?}"; then
		echo "$(basename "$0"): failed to remove ${SRV_DIR}" >&2
		return 1
	fi
}

clean_user() {
	if getent passwd "${WEB_USER}" >/dev/null; then
		if ! userdel "${WEB_USER}"; then
			echo "$(basename "$0"): failed to remove user ${WEB_USER} (is ${SERVER_BIN} still running?)" >&2
			return 1
		fi
	fi
	# userdel may have already removed the group.
	if getent group "${WEB_GROUP}" >/dev/null; then
		if ! groupdel "${WEB_GROUP}"; then
			echo "$(basename "$0"): failed to remove group ${WEB_GROUP}" >&2
			return 1
		fi
	fi
}

clean_rc() {
	if [[ ! -x /sbin/openrc-run ]]; then
		echo "$(basename "$0"): openrc not found. skipping clean_rc..."
		return 0
	fi

	if [[ -f "${RC_INIT_PATH}" ]]; then
		if ! rc-service "${RC_SVC}" stop; then
			echo "$(basename "$0"): failed to stop ${RC_SVC}" >&2
			return 1
		fi
		# fine if it was never added to a runlevel
		rc-update -a del "${RC_SVC}"
	fi
	if ! rm -f "${RC_INIT_PATH}" "${RC_CONF_PATH}"; then
		echo "$(basename "$0"): failed to remove ${RC_SVC} service files" >&2
		return 1
	fi
}

create_user() {
	if ! getent group "${WEB_GROUP}" >/dev/null; then
		if ! groupadd -r "${WEB_GROUP}"; then
			echo "$(basename "$0"): failed to create group ${WEB_GROUP}" >&2
			return 1
		fi
	fi
	if ! getent passwd "${WEB_USER}" >/dev/null; then
		# gentoo uses home: /dev/null, login: /sbin/nologin
		if ! useradd -r -M -g "${WEB_GROUP}" -d /dev/null -s /sbin/nologin "${WEB_USER}"; then
			echo "$(basename "$0"): failed to create user ${WEB_USER}" >&2
			return 1
		fi
	fi
	if ! usermod -aG "${WEB_GROUP}" "${JANUS_USER}"; then
		echo "$(basename "$0"): failed to add ${JANUS_USER} to group ${WEB_GROUP}" >&2
		return 1
	fi
}

install_rc() {
	if [[ ! -x /sbin/openrc-run ]]; then
		echo "$(basename "$0"): openrc not found. skipping install_rc..."
		return 0
	fi

	if ! install -m 755 "${RC_INIT_SRC}" "${RC_INIT_PATH}"; then
		echo "$(basename "$0"): failed to install ${RC_INIT_PATH}" >&2
		return 1
	fi
	# keep local edits
	if [[ ! -f "${RC_CONF_PATH}" ]]; then
		if ! install -m 644 "${RC_CONF_SRC}" "${RC_CONF_PATH}"; then
			echo "$(basename "$0"): failed to install ${RC_CONF_PATH}" >&2
			return 1
		fi
	fi
}

build_frontend() {
	if ! sudo -H -u "${BUILD_USER}" npm run build; then
		echo "$(basename "$0"): npm run build failed" >&2
		return 1
	fi
	if [[ ! -f "${DIST_DIR}/index.html" ]]; then
		echo "$(basename "$0"): npm run build produced no ${DIST_DIR}/index.html" >&2
		return 1
	fi
}

install_frontend() {
	# drop old hashed bundles
	if ! rm -rf "${WEB_DIR:?}"; then
		echo "$(basename "$0"): failed to remove ${WEB_DIR}" >&2
		return 1
	fi
	if ! install -d -m 755 "${WEB_DIR}"; then
		echo "$(basename "$0"): failed to create ${WEB_DIR}" >&2
		return 1
	fi
	if ! cp -r "${DIST_DIR}/." "${WEB_DIR}/"; then
		echo "$(basename "$0"): failed to install ${WEB_DIR}" >&2
		return 1
	fi
	if ! chmod -R u=rwX,go=rX "${WEB_DIR}"; then
		echo "$(basename "$0"): failed to set permissions on ${WEB_DIR}" >&2
		return 1
	fi
}

# Must be ran with superuser privileges.
if [[ $EUID -ne 0 ]]; then
	echo "$(basename "$0"): Must be ran with superuser privileges" >&2
	exit 1
fi

while getopts "hcu" opt; do
	case "$opt" in
	h)
		usage
		exit 0
		;;
	c)
		CLEAN=true
		;;
	u)
		UPDATE=true
		;;
	*)
		usage
		exit 1
		;;
	esac
done
shift $((OPTIND - 1))

if [[ "${CLEAN}" == true ]]; then
	if ! clean_rc; then
		exit 1
	fi
	if ! clean_user; then
		exit 1
	fi
	if ! clean_files; then
		exit 1
	fi
	echo "removed ${SRV_DIR} and ${WEB_USER}:${WEB_GROUP}"
	exit 0
fi

if ! cd "${SCRIPT_DIR}"; then
	echo "$(basename "$0"): failed to cd to ${SCRIPT_DIR}" >&2
	exit 1
fi

if [[ "${UPDATE}" == true ]]; then
	if [[ ! -d "${WEB_DIR}" ]]; then
		echo "$(basename "$0"): not installed: ${WEB_DIR}" >&2
		exit 1
	fi
	if ! build_frontend; then
		exit 1
	fi
	if ! install_frontend; then
		exit 1
	fi
	echo "updated ${WEB_DIR}"
	exit 0
fi

# Preconditions.
if ! getent passwd "${JANUS_USER}" >/dev/null; then
	echo "$(basename "$0"): janus user doesn't exist: ${JANUS_USER}" >&2
	exit 1
fi
if [[ ! -x "${BUILD_SCRIPT}" ]]; then
	echo "$(basename "$0"): missing or not executable: ${BUILD_SCRIPT}" >&2
	exit 1
fi
if [[ ! -f "${KEY_SRC}" ]]; then
	echo "$(basename "$0"): missing key: ${KEY_SRC}" >&2
	exit 1
fi
if [[ ! -f "${CERT_SRC}" ]]; then
	echo "$(basename "$0"): missing cert: ${CERT_SRC}" >&2
	exit 1
fi
if [[ ! -f "${RC_INIT_SRC}" ]]; then
	echo "$(basename "$0"): missing init script: ${RC_INIT_SRC}" >&2
	exit 1
fi
if [[ ! -f "${RC_CONF_SRC}" ]]; then
	echo "$(basename "$0"): missing conf: ${RC_CONF_SRC}" >&2
	exit 1
fi

# Build everything before touching the existing install.
if ! build_frontend; then
	exit 1
fi
if ! sudo -H -u "${BUILD_USER}" "${BUILD_SCRIPT}"; then
	echo "$(basename "$0"): ${BUILD_SCRIPT} failed" >&2
	exit 1
fi
if [[ ! -f "${SCRIPT_DIR}/${SERVER_BIN}" ]]; then
	echo "$(basename "$0"): ${BUILD_SCRIPT} produced no ${SERVER_BIN}" >&2
	exit 1
fi

# Deploy.
if ! create_user; then
	exit 1
fi
if ! clean_files; then
	exit 1
fi
if ! install -d -m 755 "${SRV_DIR}" "${BIN_DIR}"; then
	echo "$(basename "$0"): failed to create ${SRV_DIR}" >&2
	exit 1
fi
if ! install -m 755 "${SCRIPT_DIR}/${SERVER_BIN}" "${BIN_DIR}/${SERVER_BIN}"; then
	echo "$(basename "$0"): failed to install ${SERVER_BIN}" >&2
	exit 1
fi
if ! install -m 644 "${CERT_SRC}" "${TLS_CERT_PATH}"; then
	echo "$(basename "$0"): failed to install cert" >&2
	exit 1
fi
if ! install -m 640 -g "${WEB_GROUP}" "${KEY_SRC}" "${TLS_KEY_PATH}"; then
	echo "$(basename "$0"): failed to install key" >&2
	exit 1
fi
if ! install_frontend; then
	exit 1
fi
if ! install_rc; then
	exit 1
fi

echo "deployed to ${SRV_DIR}"
