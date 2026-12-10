#!/data/data/com.termux/files/usr/bin/bash
# Watch /sdcard/ocr_in.png, OCR it on-phone, write text to /sdcard/ocr_out.txt
IN=/storage/emulated/0/ocr_in.png
OUT=/storage/emulated/0/ocr_out.txt
CROP=/storage/emulated/0/ocr_crop.png
LAST=""
echo "ocr_watch started $(date '+%H:%M:%S')" > "$OUT"
while true; do
  if [ -f "$IN" ]; then
    SUM=$(md5sum "$IN" 2>/dev/null | cut -d' ' -f1)
    if [ -n "$SUM" ] && [ "$SUM" != "$LAST" ]; then
      LAST="$SUM"
      T0=$(date +%s)
      {
        echo "=== $(date '+%H:%M:%S') ==="
        echo "--- full psm6 ---"
        tesseract "$IN" stdout -l chi_sim+eng --psm 6 2>/dev/null
        echo "--- crop panel psm6 ---"
        magick "$IN" -crop 70%x50%+15%+30% +repage "$CROP" 2>/dev/null
        if [ -f "$CROP" ]; then
          tesseract "$CROP" stdout -l chi_sim+eng --psm 6 2>/dev/null
        fi
        echo "--- done $(( $(date +%s) - T0 ))s ---"
      } > "$OUT"
    fi
  fi
  sleep 1
done
