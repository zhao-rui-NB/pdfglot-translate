#!/bin/sh
# Makes one file for Linux from the packed program:
#   packaging/appimage.sh dist/PDFGlot build/pdfglot/pdfglot.png dist/PDFGlot-1.2.3-linux-x64.AppImage
# appimagetool and the runtime must be in $TOOLS, the workflow "package" downloads them.
set -eu
folder=$(mktemp -d)
cp -r "$1/." "$folder"
cp "$2" "$folder/pdfglot.png"
cp "$(dirname "$0")/pdfglot.desktop" "$folder"
ln -s PDFGlot "$folder/AppRun"
ARCH=x86_64 "$TOOLS/appimagetool" --appimage-extract-and-run --no-appstream \
    --runtime-file "$TOOLS/runtime" "$folder" "$3"
rm -r "$folder"
