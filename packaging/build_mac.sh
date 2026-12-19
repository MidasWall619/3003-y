#!/usr/bin/env bash
# Build smpak.app and a drag-to-Applications .dmg (run on macOS from the repo root).
set -euo pipefail
VERSION=$(python3 -c "import smpak; print(smpak.__version__)")
ARCH=$(uname -m)
rm -rf build dist
pyinstaller packaging/smpak.spec --noconfirm
# Ad-hoc sign the whole bundle so it launches on Apple Silicon (no Developer ID here).
codesign --force --deep --sign - dist/smpak.app
codesign --verify --deep --strict dist/smpak.app

# The frozen app must pass its own end-to-end test before we ship it.
SMPAK_SELFTEST_LOG="$PWD/dist/selftest.log" QT_QPA_PLATFORM=offscreen \
  dist/smpak.app/Contents/MacOS/smpak --selftest --strict || { cat dist/selftest.log; exit 1; }
cat dist/selftest.log

STAGE=$(mktemp -d)
cp -R dist/smpak.app "$STAGE/"
ln -s /Applications "$STAGE/Applications"
hdiutil create -volname "smpak $VERSION" -srcfolder "$STAGE" -ov -format UDZO \
  "dist/smpak-$VERSION-macos-$ARCH.dmg"
rm -rf "$STAGE"
ls -lh dist/*.dmg
