#!/bin/sh
# Build, sign and notarize Partfolio.app on a CI runner. Prints the path of the finished ZIP.
# Needs MACOS_CERTIFICATE_P12 (base64), MACOS_CERTIFICATE_PASSWORD, NOTARY_KEY_P8, NOTARY_KEY_ID and NOTARY_ISSUER_ID.
set -eu
HERE=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
WORK=$(mktemp -d)
KEYCHAIN=$WORK/signing.keychain-db
PASSWORD=$(uuidgen)
trap 'security delete-keychain "$KEYCHAIN" 2>/dev/null || true; rm -rf "$WORK"' EXIT
security create-keychain -p "$PASSWORD" "$KEYCHAIN"
security set-keychain-settings -lut 3600 "$KEYCHAIN"
security unlock-keychain -p "$PASSWORD" "$KEYCHAIN"
printf '%s' "$MACOS_CERTIFICATE_P12" | base64 --decode > "$WORK/certificate.p12"
security import "$WORK/certificate.p12" -P "$MACOS_CERTIFICATE_PASSWORD" -A -t cert -f pkcs12 -k "$KEYCHAIN" > /dev/null
# The certificate only validates next to Apple's intermediate, which a fresh runner may lack.
curl --fail --silent --show-error --location -o "$WORK/intermediate.cer" https://www.apple.com/certificateauthority/DeveloperIDG2CA.cer
security import "$WORK/intermediate.cer" -k "$KEYCHAIN" > /dev/null 2>&1 || true  # already present on some runners
security set-key-partition-list -S apple-tool:,apple: -k "$PASSWORD" "$KEYCHAIN" > /dev/null
security list-keychains -d user -s "$KEYCHAIN" login.keychain-db
IDENTITY=$(security find-identity -v -p codesigning "$KEYCHAIN" | awk -F'"' '/Developer ID Application/ {print $2; exit}')
test -n "$IDENTITY" || { echo "No valid Developer ID Application identity in the certificate." >&2; exit 1; }
ARCHIVE=$(CODESIGN_IDENTITY="$IDENTITY" "$HERE/build.sh" | tail -1)
printf '%s' "$NOTARY_KEY_P8" > "$WORK/notary.p8"
xcrun notarytool submit "$ARCHIVE" --key "$WORK/notary.p8" --key-id "$NOTARY_KEY_ID" --issuer "$NOTARY_ISSUER_ID" --wait >&2
# Stapling succeeds only for an accepted notarization, so it is also the check.
xcrun stapler staple "$HERE/build/Partfolio.app" >&2
ditto -c -k --keepParent "$HERE/build/Partfolio.app" "$ARCHIVE"
spctl --assess --type execute --verbose "$HERE/build/Partfolio.app" >&2
echo "$ARCHIVE"
