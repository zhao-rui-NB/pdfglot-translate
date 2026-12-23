#!/bin/sh
# Makes the disk image for macOS from the packed program:
#   packaging/dmg.sh dist/PDFGlot.app dist/PDFGlot-1.2.3-mac-apple.dmg
set -eu
folder=$(mktemp -d)
cp -R "$1" "$folder"
ln -s /Applications "$folder/Applications"
cp "$(dirname "$0")/第一次開啟.txt" "$folder"
hdiutil create -volname PDFGlot -srcfolder "$folder" -format UDZO -ov "$2"
rm -r "$folder"
