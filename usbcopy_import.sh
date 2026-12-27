#!/bin/bash
set -eo pipefail
cd "$(dirname "$0")"
while IFS= read -r line || [[ -n $line ]]; do
    line=${line%$'\r'}
    [[ $line == *=* ]] || continue
    k=${line%%=*}; v=${line#*=}
    case "$k" in
        NAS_USER|USB_TASK|SOURCE_DIR|TARGET_DIR|FILENAME_FORMAT|DIRECTORY_FORMAT|DUPLICATE_DIR|ERROR_DIR|LOG_DIR|EXIFTOOL_PATH) ;;
        *) continue ;;
    esac
    if [[ $v == \"*\" ]]; then v=${v:1:${#v}-2}; fi
    if [[ ! -v $k ]]; then export "$k=$v"; fi
done < "$(if [[ -f .env ]]; then echo .env; else echo /dev/null; fi)"
: "${NAS_USER:?Set NAS_USER}"
USB_TASK=${USB_TASK:-Photo Import}
SOURCE_DIR=${SOURCE_DIR:-/volume1/usbcopy/${IMPORT_FOLDER:-Camera}}
TARGET_DIR=${TARGET_DIR:-/volume1/homes/$NAS_USER/Photos/Camera}
[[ $SOURCE_DIR == /volume[0-9]*/* && $TARGET_DIR == /* ]] || exit 2
[[ $# == 0 || ( $# == 1 && $1 == --dry-run ) ]] || exit 2
cards=$(/usr/syno/bin/synowebapi --exec-fastwebapi api=SYNO.USBCopy method=list version=1 | jq -r --arg task "$USB_TASK" '.data.tasks[] | select((.name == $task) and .status == "unmounted") | .destination_path' | sort -u)
run=()
if [[ $(id -un) != "$NAS_USER" ]]; then run=(sudo -n -u "$NAS_USER"); fi
status=0
while IFS= read -r path; do
    [[ -n $path ]] || continue
    [[ ${path%/} == "/${SOURCE_DIR#/*/}" || ${path%/} == "$SOURCE_DIR" ]] || exit 2
    opts=()
    for k in FILENAME_FORMAT DIRECTORY_FORMAT DUPLICATE_DIR ERROR_DIR LOG_DIR EXIFTOOL_PATH; do
        if [[ -v $k ]]; then opts+=("$k=${!k}"); fi
    done
    "${run[@]}" env "${opts[@]}" bash ./synology-photos-auto-sort.sh "$SOURCE_DIR" "$TARGET_DIR" "$@" || status=1
done <<< "$cards"
exit "$status"
