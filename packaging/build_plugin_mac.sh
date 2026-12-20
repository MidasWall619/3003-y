#!/usr/bin/env bash
# Build the smpak Engine plug-in (universal VST3 + AU + standalone) and a .pkg installer.
set -euo pipefail
VERSION="0.4.0"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
BUILD="$ROOT/build-plugin-mac"
OUT="$ROOT/dist"
ART="$BUILD/SmpakEngine_artefacts/Release"
NAME="smpak Engine"

cmake -S "$ROOT/plugin" -B "$BUILD" -G Xcode -DCMAKE_OSX_ARCHITECTURES="arm64;x86_64"
cmake --build "$BUILD" --config Release --target SmpakEngine_VST3 SmpakEngine_AU SmpakEngine_Standalone -- -quiet

STAGE="$(mktemp -d)"
mkdir -p "$STAGE/vst3" "$STAGE/au" "$STAGE/app" "$OUT"
cp -R "$ART/VST3/$NAME.vst3"      "$STAGE/vst3/"
cp -R "$ART/AU/$NAME.component"   "$STAGE/au/"
cp -R "$ART/Standalone/$NAME.app" "$STAGE/app/"
for b in "$STAGE/vst3/$NAME.vst3" "$STAGE/au/$NAME.component" "$STAGE/app/$NAME.app"; do
  codesign --force --deep --sign - "$b"      # ad-hoc: lets Apple Silicon load it
done
lipo -info "$STAGE/vst3/$NAME.vst3/Contents/MacOS/$NAME"

ID=io.github.midaswall619.smpak.engine
pkgbuild --root "$STAGE/vst3" --install-location "/Library/Audio/Plug-Ins/VST3" --identifier $ID.vst3 --version "$VERSION" "$STAGE/vst3.pkg"
pkgbuild --root "$STAGE/au" --install-location "/Library/Audio/Plug-Ins/Components" --identifier $ID.au --version "$VERSION" "$STAGE/au.pkg"
pkgbuild --root "$STAGE/app" --install-location "/Applications" --identifier $ID.app --version "$VERSION" "$STAGE/app.pkg"
cat > "$STAGE/distribution.xml" <<XML
<?xml version="1.0" encoding="utf-8"?>
<installer-gui-script minSpecVersion="2">
  <title>smpak Engine</title>
  <options customize="allow" require-scripts="false" hostArchitectures="arm64,x86_64"/>
  <choices-outline><line choice="vst3"/><line choice="au"/><line choice="app"/></choices-outline>
  <choice id="vst3" title="VST3 plug-in (Ableton Live, most DAWs)"><pkg-ref id="$ID.vst3"/></choice>
  <choice id="au" title="Audio Unit (Logic, GarageBand)"><pkg-ref id="$ID.au"/></choice>
  <choice id="app" title="Standalone app"><pkg-ref id="$ID.app"/></choice>
  <pkg-ref id="$ID.vst3">vst3.pkg</pkg-ref>
  <pkg-ref id="$ID.au">au.pkg</pkg-ref>
  <pkg-ref id="$ID.app">app.pkg</pkg-ref>
</installer-gui-script>
XML
productbuild --distribution "$STAGE/distribution.xml" --package-path "$STAGE" "$OUT/smpak-Engine-$VERSION-mac.pkg"
rm -rf "$STAGE"
ls -lh "$OUT"/*.pkg
