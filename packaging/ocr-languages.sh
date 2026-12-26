#!/bin/sh
# Fetches the files that text recognition needs, one per language: packaging/ocr-languages.sh FOLDER [language ...]
set -eu
FOLDER="$1"; shift
[ $# -gt 0 ] || set -- eng hin tel tam kan mal mar ben urd guj pan ara fra deu spa ita por rus jpn kor chi_sim
FROM=https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/87416418657359cb625c412a48b6e1d6d41c29bd
mkdir -p "$FOLDER"
for language; do
    [ -s "$FOLDER/$language.traineddata" ] && continue
    curl -fsSL --retry 3 -o "$FOLDER/.$language" "$FROM/$language.traineddata"
    mv "$FOLDER/.$language" "$FOLDER/$language.traineddata"
done
