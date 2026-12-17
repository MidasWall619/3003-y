#!/usr/bin/env bash
# Builds the 3003-y plugins (universal) and wraps them in a macOS .pkg installer.
# Needs Xcode (or Command Line Tools) and CMake. Run from the repo root:
#   ./packaging/build_mac_installer.sh
set -euo pipefail
VERSION="1.0.0"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
BUILD="$ROOT/build-mac"
OUT="$ROOT/dist"
ART="$BUILD/Y3003y_artefacts/Release"

if [ ! -d "$ART/VST3/3003-y.vst3" ]; then
  cmake -S "$ROOT" -B "$BUILD" -G Xcode -DCMAKE_OSX_ARCHITECTURES="arm64;x86_64"
  cmake --build "$BUILD" --config Release -j 8
fi

STAGE="$(mktemp -d)"
mkdir -p "$STAGE/vst3" "$STAGE/au" "$STAGE/app" "$OUT"
cp -R "$ART/VST3/3003-y.vst3"      "$STAGE/vst3/"
cp -R "$ART/AU/3003-y.component"   "$STAGE/au/"
cp -R "$ART/Standalone/3003-y.app" "$STAGE/app/"

# Ad-hoc sign so Apple Silicon will load the bundles (no Developer ID needed)
for b in "$STAGE/vst3/3003-y.vst3" "$STAGE/au/3003-y.component" "$STAGE/app/3003-y.app"; do
  codesign --force --deep --sign - "$b"
done

pkgbuild --root "$STAGE/vst3" --install-location "/Library/Audio/Plug-Ins/VST3" \
  --identifier com.y3003.synth.vst3 --version "$VERSION" "$STAGE/vst3.pkg"
pkgbuild --root "$STAGE/au" --install-location "/Library/Audio/Plug-Ins/Components" \
  --identifier com.y3003.synth.au --version "$VERSION" "$STAGE/au.pkg"
pkgbuild --root "$STAGE/app" --install-location "/Applications" \
  --identifier com.y3003.synth.app --version "$VERSION" "$STAGE/app.pkg"

cat > "$STAGE/distribution.xml" <<XML
<?xml version="1.0" encoding="utf-8"?>
<installer-gui-script minSpecVersion="2">
  <title>3003-y</title>
  <options customize="allow" require-scripts="false" hostArchitectures="arm64,x86_64"/>
  <choices-outline>
    <line choice="vst3"/><line choice="au"/><line choice="app"/>
  </choices-outline>
  <choice id="vst3" title="VST3 plug-in"><pkg-ref id="com.y3003.synth.vst3"/></choice>
  <choice id="au" title="Audio Unit (Logic, GarageBand)"><pkg-ref id="com.y3003.synth.au"/></choice>
  <choice id="app" title="Standalone app"><pkg-ref id="com.y3003.synth.app"/></choice>
  <pkg-ref id="com.y3003.synth.vst3">vst3.pkg</pkg-ref>
  <pkg-ref id="com.y3003.synth.au">au.pkg</pkg-ref>
  <pkg-ref id="com.y3003.synth.app">app.pkg</pkg-ref>
</installer-gui-script>
XML

productbuild --distribution "$STAGE/distribution.xml" --package-path "$STAGE" "$OUT/3003-y-$VERSION-mac.pkg"
rm -rf "$STAGE"
echo "Installer: $OUT/3003-y-$VERSION-mac.pkg"
