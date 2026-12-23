#!/usr/bin/env bash
# 将 Web 应用封装为 Android APK（WebView 壳 + 桌面「明日规划」卡片）
# 依赖: JDK 8+、Android SDK build-tools 34.0.0、platforms/android-34
set -euo pipefail
cd "$(dirname "$0")"

SDK="${ANDROID_SDK_ROOT:-/root/android-sdk}"
BT="$SDK/build-tools/34.0.0"
PLAT="$SDK/platforms/android-34/android.jar"
OUT="FuturesPlanner.apk"
# 签名密钥只保存在本地, 不入库; 密码可用环境变量 FUTURES_KS_PASS 覆盖
KS_PASS="${FUTURES_KS_PASS:-futures123}"

rm -rf build
mkdir -p build/gen build/classes build/dex

# 1) 资源编译 + 链接（生成 R.java 与基础 APK）
"$BT/aapt2" compile --dir res -o build/res.zip
"$BT/aapt2" link -o build/base.apk -I "$PLAT" \
  --manifest AndroidManifest.xml -R build/res.zip \
  --java build/gen --min-sdk-version 24 --target-sdk-version 34 \
  --version-code 11 --version-name 1.7.3 --auto-add-overlay

# 2) 编译 Java 源码
javac -source 8 -target 8 -encoding UTF-8 -bootclasspath "$PLAT" \
  -d build/classes $(find java build/gen -name "*.java")

# 3) 转 dex
"$BT/d8" --lib "$PLAT" --min-api 24 --output build/dex \
  $(find build/classes -name "*.class")

# 4) 把 dex 打进 APK、对齐、签名
cp build/base.apk build/app-unsigned.apk
(cd build/dex && zip -q -j ../app-unsigned.apk classes.dex)
"$BT/zipalign" -f -p 4 build/app-unsigned.apk build/app-aligned.apk
# 保留原签名密钥(升级安装必须同一证书): 优先从仓库根目录的 keystore 恢复
if [ -f futures.keystore ]; then
  cp -f futures.keystore build/futures.keystore
elif [ -f /tmp/futures.keystore.bak ]; then
  cp -f /tmp/futures.keystore.bak build/futures.keystore
fi
if [ ! -f build/futures.keystore ]; then
  keytool -genkeypair -keystore build/futures.keystore -alias futures \
    -keyalg RSA -keysize 2048 -validity 10000 \
    -storepass "$KS_PASS" -keypass "$KS_PASS" \
    -dname "CN=Futures Planner,O=Futures,C=CN"
fi
# 导出到仓库根目录, 供下次打包复用, 保证签名证书不变
cp -f build/futures.keystore futures.keystore
"$BT/apksigner" sign --ks build/futures.keystore --ks-key-alias futures \
  --ks-pass "pass:$KS_PASS" --key-pass "pass:$KS_PASS" \
  --out "$OUT" build/app-aligned.apk

"$BT/apksigner" verify "$OUT"
echo "OK -> $(pwd)/$OUT"
