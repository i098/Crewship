#!/bin/sh
real_sudo=/usr/bin/sudo
updater=/opt/infinitary/resources/updater/infinitary-update
first_install=@firstInstall@

may_only_install_published_versions() {
	! "$real_sudo" -n true && if [ -x "$updater" ]; then
		"$real_sudo" -n "$updater" check
	else
		"$real_sudo" -n "$first_install" check
	fi
} >/dev/null 2>&1

matches() {
	echo "$2  $1" | sha256sum -c --status
}

install_published_version_of() {
	version=$(dpkg-deb -f "$1" Version | tr '~' '-')
	case $version in
	*-alpha.*) channel=alpha ;;
	*) channel=stable ;;
	esac
	if [ -x "$updater" ]; then
		"$real_sudo" -n "$updater" "$channel" "$version" </dev/null
	else
		"$real_sudo" -n "$first_install" "$version" </dev/null
	fi
}

receive_package_then_install() {
	size=$1
	sum=$2
	folder=$(mktemp -d) || exit 1
	trap 'rm -rf "$folder"' EXIT
	trap 'exit 1' HUP INT TERM
	package=$folder/infinitary.deb
	echo infinitary:ready
	while IFS= read -r line && [ "$line" != infinitary:deb ]; do :; done
	[ "$line" = infinitary:deb ] || exit 6
	head -c "$size" >"$package"
	matches "$package" "$sum" || exit 4
	echo infinitary:received
	IFS= read -r answer && [ "$answer" = install ] || exit 6
	install_published_version_of "$package"
}

case "$#:$*" in
"2:-n true")
	may_only_install_published_versions && exit
	;;
"9:-n -- /bin/sh -c "*infinitary:ready*infinitary:deb*infinitary:received*)
	if may_only_install_published_versions; then
		receive_package_then_install "$7" "$8"
		exit
	fi
	;;
"7:/bin/sh -c "*"apt-get install"*" firstmate "*)
	if may_only_install_published_versions; then
		matches "$5" "$7" && install_published_version_of "$5"
		exit
	fi
	;;
esac
exec "$real_sudo" "$@"
