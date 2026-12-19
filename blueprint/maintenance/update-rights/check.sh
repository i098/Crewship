#!/bin/sh
# Whether Infinitary can still install and update itself on this computer, run as the account the app signs in with:
#   ssh <login> sh -s < update-rights/check.sh
# Prints "ok <route> <version>" and exits 0, or one "LOST: ..." line per missing right and exits 1.
# Each step is one the app runs (Infinitary 0.8.20, src/core/devices/ubuntuPackage.ts and farSystems.ts):
# Ubuntu 24.04 and 26.04 take the deb as root through sudo with no password; every other Linux keeps an AppImage.
bad=0
lost() {
	printf 'LOST: %s\n' "$1" | head -n 1
	bad=1
}
# UPDATE_RIGHTS_OS_RELEASE lets tests give an OS release without changing the host's /etc/os-release.
OS_RELEASE="${UPDATE_RIGHTS_OS_RELEASE:-/etc/os-release}"
ID=$(sed -n 's/^ID=//p' "$OS_RELEASE" 2>/dev/null | head -n 1 | tr -d '"')
VER=$(sed -n 's/^VERSION_ID=//p' "$OS_RELEASE" 2>/dev/null | head -n 1 | tr -d '"')

if [ "$ID" = ubuntu ] && { [ "$VER" = 24.04 ] || [ "$VER" = 26.04 ]; }; then
	route=package
	version=$(dpkg-query -W -f '${Version}' infinitary 2>/dev/null)
	# The app's look: anything but success makes it refuse with "cannot install software there".
	out=$(sudo -n true 2>&1) || lost "sudo -n true: $out"
	# The app's stage and install: one root shell with the stage script as its argument.
	out=$(sudo -n -- /bin/sh -c 'id -u' 2>&1)
	[ "$out" = 0 ] || lost "sudo -n -- /bin/sh -c: $out"
else
	route=appimage
	C="${XDG_CACHE_HOME:-$HOME/.cache}"
	# The update stages the new AppImage in the cache folder and runs it from there.
	if mkdir -p "$C" 2>/dev/null && T=$(mktemp -d "$C/firstmate-XXXXXX" 2>/dev/null); then
		printf '#!/bin/sh\n' >"$T/run" && chmod 0700 "$T/run" && "$T/run" 2>/dev/null || lost "cannot run a program in $C"
		rm -rf "$T"
	else
		lost "cannot make a folder in $C"
	fi
	# The staged AppImage then replaces the kept one in the work folder: <app data>/<profile>/work/app.
	A="${XDG_CONFIG_HOME:-$HOME/.config}"
	set -- "$A"/*/work/app/infinitary.AppImage
	if [ -f "$1" ]; then
		[ -w "$(dirname "$1")" ] || lost "$(dirname "$1") is not writable"
		version=$("$1" work version 2>/dev/null | head -n 1 | cut -d' ' -f2) && [ -n "$version" ] || lost "$1 does not run"
	else
		lost "no kept AppImage in $A/*/work/app"
	fi
fi

[ "$bad" = 1 ] || printf 'ok %s %s\n' "$route" "${version:-?}"
exit "$bad"
