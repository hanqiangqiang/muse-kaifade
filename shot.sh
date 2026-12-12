#!/bin/bash
# 截图工具：adb -s 127.0.0.1:15559 shell screencap -p 直出 PNG，校验头+大小
# 用法：shot.sh <目录> <文件名(不含.png)>
set -u
ADB="$HOME/workspace/android-emulator/sdk/platform-tools/adb"
DIR="$1"; NAME="$2"
mkdir -p "$DIR"
F="$DIR/$NAME.png"
"$ADB" -s 127.0.0.1:15559 shell screencap -p > "$F"
SZ=$(stat -c%s "$F" 2>/dev/null || echo 0)
HDR=$(head -c4 "$F" | od -An -tx1 | tr -d ' \n')
if [ "$HDR" = "89504e47" ] && [ "$SZ" -gt 51200 ]; then
  echo "OK $F $SZ bytes"
else
  echo "BAD $F size=$SZ hdr=$HDR — retry once"
  "$ADB" -s 127.0.0.1:15559 shell screencap -p > "$F"
  SZ=$(stat -c%s "$F" 2>/dev/null || echo 0)
  HDR=$(head -c4 "$F" | od -An -tx1 | tr -d ' \n')
  if [ "$HDR" = "89504e47" ] && [ "$SZ" -gt 51200 ]; then echo "OK-retry $F $SZ bytes"; else echo "FAIL $F size=$SZ hdr=$HDR"; fi
fi
