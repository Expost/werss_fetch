#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
SDK="${ANDROID_HOME:-$HOME/android-sdk}"
BT="$SDK/build-tools/34.0.0"
JAR="$SDK/platforms/android-29/android.jar"
APK="$ROOT/apk"
BOOTSTRAP="$APK/assets/bootstrap.tar.gz"
[ -f "$BOOTSTRAP" ] || {
  echo "缺少 apk/assets/bootstrap.tar.gz" >&2
  echo "先安装 Git LFS 并拉取资产：git lfs install && git lfs pull" >&2
  echo "重建方法见 apk/README.md" >&2
  exit 1
}
if grep -a -q -m 1 '^version https://git-lfs.github.com/spec/v1$' "$BOOTSTRAP"; then
  echo "apk/assets/bootstrap.tar.gz 只是 Git LFS 指针" >&2
  echo "先安装 Git LFS，再执行：git lfs pull" >&2
  exit 1
fi
rm -rf "$APK/build"
mkdir -p "$APK/build/classes" "$APK/build/dex" "$APK/build/gen"
"$BT/aapt2" compile --dir "$APK/res" -o "$APK/build/res.zip"
"$BT/aapt2" link -o "$APK/build/base.apk" -I "$JAR" \
  --manifest "$APK/AndroidManifest.xml" -A "$APK/assets" -R "$APK/build/res.zip" \
  --java "$APK/build/gen" \
  --min-sdk-version 29 --target-sdk-version 29 --version-code 8 --version-name 0.8.0
javac -source 8 -target 8 -Xlint:-options -classpath "$JAR" \
  -d "$APK/build/classes" $(find "$APK/src" "$APK/build/gen" -name '*.java')
"$BT/d8" --lib "$JAR" --output "$APK/build/dex" $(find "$APK/build/classes" -name '*.class')
( cd "$APK/build" && zip -q -j base.apk dex/classes.dex )
"$BT/zipalign" -f 4 "$APK/build/base.apk" "$APK/build/aligned.apk"
KEYSTORE="${KEYSTORE:-$HOME/.android/debug.keystore}"
if [ ! -f "$KEYSTORE" ]; then
  keytool -genkeypair -keystore "$KEYSTORE" -storepass android \
    -keypass android -alias androiddebugkey -keyalg RSA -keysize 2048 -validity 10000 \
    -dname "CN=Android Debug,O=Android,C=US"
fi
"$BT/apksigner" sign --ks "$KEYSTORE" --ks-pass pass:android \
  --key-pass pass:android --out "$APK/build/werss.apk" "$APK/build/aligned.apk"
echo "$APK/build/werss.apk"
