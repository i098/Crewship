releases=https://downloads.getinfinitary.com/releases

[ "$#" = 1 ] || exit 2
[ "$1" != check ] || exit 0
version=$1
[[ $version =~ ^[0-9]+\.[0-9]+\.[0-9]+(-alpha\.[0-9]+)?$ ]] || exit 2
if [ -e /opt/infinitary ]; then
	echo "Infinitary is already installed; its own updater updates it." >&2
	exit 3
fi

package=infinitary-$version-linux-$(/usr/bin/dpkg --print-architecture).deb
folder=$(mktemp -d /tmp/infinitary-first-install-XXXXXX)
trap 'rm -rf "$folder"' EXIT
chmod 755 "$folder"
cd "$folder"
for file in "$package" "$package.sha256"; do
	curl --disable --fail --silent --show-error --proto =https --output "$file" "$releases/v$version/$file"
done
sha256sum --check --strict --status "$package.sha256"
DEBIAN_FRONTEND=noninteractive /usr/bin/apt-get install -y "./$package"
/usr/bin/loginctl enable-linger "$SUDO_USER" || echo infinitary:linger=off
