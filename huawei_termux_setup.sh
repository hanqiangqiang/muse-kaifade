#!/data/data/com.termux/files/usr/bin/bash
LOG=/sdcard/huawei_setup_log.txt
echo "=== setup start $(date '+%H:%M:%S') ===" > "$LOG"
echo "--- pkg upgrade ---" >> "$LOG"
pkg upgrade -y >> "$LOG" 2>&1
echo "UPGRADE_EXIT=$?" >> "$LOG"
echo "--- pkg install tesseract imagemagick ---" >> "$LOG"
pkg install -y tesseract imagemagick >> "$LOG" 2>&1
echo "INSTALL_EXIT=$?" >> "$LOG"
echo "--- versions ---" >> "$LOG"
tesseract --version >> "$LOG" 2>&1
magick -version >> "$LOG" 2>&1
echo "--- tessdata before ---" >> "$LOG"
ls "$PREFIX/share/tessdata/" >> "$LOG" 2>&1
echo "--- download chi_sim via jsDelivr ---" >> "$LOG"
curl -L --fail -o "$PREFIX/share/tessdata/chi_sim.traineddata" "https://cdn.jsdelivr.net/gh/tesseract-ocr/tessdata_fast@main/chi_sim.traineddata" >> "$LOG" 2>&1
echo "CURL_EXIT=$?" >> "$LOG"
ls -la "$PREFIX/share/tessdata/" >> "$LOG" 2>&1
echo "=== setup done $(date '+%H:%M:%S') ===" >> "$LOG"
