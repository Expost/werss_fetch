#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SDK="${ANDROID_HOME:-$HOME/android-sdk}"
BT="$SDK/build-tools/34.0.0"
JAR="$SDK/platforms/android-29/android.jar"
APK="$ROOT/apk"
[ -f "$APK/assets/bootstrap.tar.gz" ] || {
  echo "缺少 apk/assets/bootstrap.tar.gz" >&2
  echo "需要从已安装 Termux 的 root 手机打包 runtime + app + models，见 apk/README.md" >&2
  exit 1
}
rm -rf "$APK/build"
mkdir -p "$APK/build/classes" "$APK/build/dex"
javac -source 8 -target 8 -Xlint:-options -classpath "$JAR" \
  -d "$APK/build/classes" $(find "$APK/src" -name '*.java')
"$BT/d8" --lib "$JAR" --output "$APK/build/dex" $(find "$APK/build/classes" -name '*.class')
"$BT/aapt2" link -o "$APK/build/base.apk" -I "$JAR" \
  --manifest "$APK/AndroidManifest.xml" -A "$APK/assets" \
  --min-sdk-version 29 --target-sdk-version 29 --version-code 6 --version-name 0.6.0
( cd "$APK/build" && zip -q -j base.apk dex/classes.dex )
"$BT/zipalign" -f 4 "$APK/build/base.apk" "$APK/build/aligned.apk"
if [ ! -f "$APK/build/debug.keystore" ]; then
  keytool -genkeypair -keystore "$APK/build/debug.keystore" -storepass android \
    -keypass android -alias androiddebugkey -keyalg RSA -keysize 2048 -validity 10000 \
    -dname "CN=Android Debug,O=Android,C=US"
fi
"$BT/apksigner" sign --ks "$APK/build/debug.keystore" --ks-pass pass:android \
  --key-pass pass:android --out "$APK/build/werss.apk" "$APK/build/aligned.apk"
echo "$APK/build/werss.apk"
