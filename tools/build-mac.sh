#!/bin/bash
set -euo pipefail
root=$(cd "$(dirname "$0")/.." && pwd)
out=${1:-"$root/dist"}
mkdir -p "$out"
out=$(cd "$out" && pwd)
work=$(mktemp -d)
mount="$work/mount"
cleanup() {
  if mount | grep -Fq " on $mount "; then hdiutil detach "$mount" -quiet; fi
  rm -rf "$work"
}
trap cleanup EXIT
mkdir "$mount"
curl --fail --location --retry 3 'https://archive.mozilla.org/pub/thunderbird/releases/153.8.0esr/mac/ru/Thunderbird%20153.8.0esr.dmg' -o "$work/core.dmg"
echo "1a35a1e1d231e04833c90e34ba621769079c79d311836c87dc32257e35d9115e159be84722ebac58c869f211cc0767cf5dcf2c7ad99fc9a7a34bb3a2b49afefa  $work/core.dmg" | shasum -a 512 -c -
hdiutil attach "$work/core.dmg" -mountpoint "$mount" -readonly -nobrowse
app="$work/Sova.app"
ditto "$mount/Thunderbird.app" "$app"
hdiutil detach "$mount" -quiet
python3 "$root/tools/configure.py" "$app"
CGO_ENABLED=0 GOOS=darwin GOARCH=amd64 go build -trimpath -o "$app/Contents/MacOS/sova" "$root/launcher/main.go"
codesign --force --deep --sign - "$app"
codesign --verify --deep --strict "$app"
ditto -c -k --keepParent "$app" "$out/Sova-0.2.1-preview-Intel.zip"
mkdir "$work/installer"
ditto "$app" "$work/installer/Sova.app"
ln -s /Applications "$work/installer/Applications"
hdiutil create -quiet -format UDZO -volname "Sova 0.2.1 Preview" -srcfolder "$work/installer" "$out/Sova-0.2.1-preview-Intel.dmg"
