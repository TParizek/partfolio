#!/bin/sh
# Build Partfolio.app into macos/build. With CODESIGN_IDENTITY set, sign it for distribution outside the App Store.
set -eu
HERE=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
VERSION=$("$HERE/../partfolio" --version)
APP=$HERE/build/Partfolio.app
rm -rf "$HERE/build"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
xcrun swiftc -O -swift-version 5 -target arm64-apple-macos13.0 -o "$APP/Contents/MacOS/Partfolio" "$HERE/main.swift"
sed "s/VERSION/$VERSION/g" "$HERE/Info.plist" > "$APP/Contents/Info.plist"
cp "$HERE/AppIcon.icns" "$APP/Contents/Resources/AppIcon.icns"
# The app carries the command-line program it runs, so the two can never be different versions.
mkdir "$APP/Contents/Resources/cli"
(cd "$HERE/.." && tar -c --exclude __pycache__ --exclude .DS_Store partfolio requirements.lock.txt LICENSE scripts web skills templates tests) | tar -x -C "$APP/Contents/Resources/cli"
if [ -n "${CODESIGN_IDENTITY:-}" ]; then
    codesign --force --options runtime --timestamp --sign "$CODESIGN_IDENTITY" "$APP"
else
    codesign --force --sign - "$APP"
fi
ditto -c -k --keepParent "$APP" "$HERE/build/Partfolio-$VERSION.zip"
echo "$HERE/build/Partfolio-$VERSION.zip"
