#!/bin/bash
# Prints Record Hole labels on the Zebra plugged into this Mac.
#
#   curl -fsS http://ADDRESS:8077/api/printer/setup | bash                 set it up (safe to run again)
#   curl -fsS http://ADDRESS:8077/api/printer/setup | bash -s remove       take it off
#
# It adds the printer to macOS if it isn't there, then keeps a small script running that asks Record Hole for labels.
# It only makes outgoing calls to Record Hole. Everything it installs is the folder and the one file named below.

SERVER="__RECORD_HOLE__"
DIR="$HOME/Library/Application Support/Record Hole Printer"
NAME="com.recordhole.printer"
PLIST="$HOME/Library/LaunchAgents/$NAME.plist"
export LC_ALL=C PATH="/usr/bin:/bin:/usr/sbin:/sbin"

queue() {      # the name of a Zebra already set up over USB
  lpstat -v 2>/dev/null | grep -iE 'usb://[^ ]*(zebra|ztc|gx4)' | sed -nE 's/^device for ([^:]+): .*/\1/p' | head -n 1
}

mac_name() { scutil --get ComputerName 2>/dev/null || hostname -s; }
mac_id() {
  local id
  id=$(scutil --get LocalHostName 2>/dev/null || hostname -s)
  id=$(printf '%s' "$id" | tr '[:upper:]' '[:lower:]' | tr -cs 'a-z0-9' '-' | cut -c1-60)
  printf '%s' "${id:-mac}"
}

stop() { launchctl bootout "gui/$(id -u)/$NAME" >/dev/null 2>&1; }

setup() {
  if [ "$(uname)" != "Darwin" ]; then echo "This is for the Mac the printer is plugged into."; return 1; fi
  if [ "$(id -u)" = 0 ]; then echo "Run this without sudo."; return 1; fi

  local q uri
  q=$(queue)
  if [ -z "$q" ]; then
    echo "Looking for the Zebra..."
    uri=$(lpinfo -v 2>/dev/null | grep -iE 'usb://[^ ]*(zebra|ztc|gx4)' | awk '{print $2}' | head -n 1)
    if [ -z "$uri" ]; then
      echo
      echo "No Zebra found over USB. Check that it's switched on (green light) and plugged in, then run this again."
      echo "USB printers this Mac can see:"
      lpinfo -v 2>/dev/null | grep 'usb://' || echo "  none"
      return 1
    fi
    lpadmin -p Zebra_Labels -E -v "$uri" -D "Zebra Labels" -m drv:///sample.drv/zebra.ppd 2>/dev/null ||
      lpadmin -p Zebra_Labels -E -v "$uri" -D "Zebra Labels" -m raw 2>/dev/null
    q=$(queue)
    if [ -z "$q" ]; then
      echo "macOS wouldn't add the printer. Add it in System Settings > Printers & Scanners, then run this again."
      return 1
    fi
  fi
  echo "Printer: $q"

  mkdir -p "$DIR" "$HOME/Library/LaunchAgents" || return 1
  curl -fsS -m 20 "$SERVER/api/printer/setup" -o "$DIR/print.sh.new" || { echo "Couldn't reach Record Hole at $SERVER."; return 1; }
  mv "$DIR/print.sh.new" "$DIR/print.sh"
  cat > "$PLIST" <<XML
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>$NAME</string>
  <key>ProgramArguments</key><array><string>/bin/bash</string><string>$DIR/print.sh</string><string>run</string></array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ThrottleInterval</key><integer>10</integer>
</dict></plist>
XML
  stop; sleep 1
  launchctl bootstrap "gui/$(id -u)" "$PLIST" || { sleep 2; launchctl bootstrap "gui/$(id -u)" "$PLIST"; } || { echo "macOS wouldn't start it."; return 1; }

  local i
  for i in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15; do
    if curl -fs -m 5 -o /dev/null "$SERVER/api/printer/on?id=$(mac_id)"; then
      echo
      echo "Ready. In Record Hole, open a record, choose Print a label, and pick \"$(mac_name)\" as the printer."
      return 0
    fi
    sleep 1
  done
  echo
  echo "It's installed, but it can't reach Record Hole in the background."
  echo "If macOS asked to let it find devices on your local network, choose Allow. You can also switch it on in"
  echo "System Settings > Privacy & Security > Local Network. Then run this again."
  return 1
}

remove() {
  stop
  rm -f "$PLIST" "$DIR/print.sh" "$DIR/label.zpl" "$DIR/head.txt"
  rmdir "$DIR" 2>/dev/null
  echo "Removed. The printer itself is still in System Settings > Printers & Scanners."
}

print_label() {      # says what went wrong, or nothing
  local q job i
  q=$(queue)
  if [ -z "$q" ]; then echo "The Mac can't find the Zebra. Is it still set up in Printers & Scanners?"; return; fi
  cupsenable "$q" 2>/dev/null; cupsaccept "$q" 2>/dev/null          # macOS pauses a printer after any hiccup
  job=$(lp -d "$q" -o raw "$DIR/label.zpl" 2>/dev/null | sed -nE 's/^request id is ([^ ]+).*/\1/p')
  if [ -z "$job" ]; then echo "macOS wouldn't take the label."; return; fi
  for i in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15; do
    lpstat -o "$q" 2>/dev/null | grep -qF "$job " || return
    sleep 1
  done
  cancel "$job" 2>/dev/null                                          # so it doesn't come out later by surprise
  echo "The printer isn't taking the label. Is it on, plugged in, and showing a steady green light?"
}

run() {
  local id name code job problem
  id=$(mac_id); name=$(mac_name)
  while :; do
    code=$(curl -s -m 40 -G --data-urlencode "id=$id" --data-urlencode "name=$name" -D "$DIR/head.txt" -o "$DIR/label.zpl" -w '%{http_code}' "$SERVER/api/printer/next")
    if [ "$code" = 200 ]; then
      job=$(tr -d '\r' < "$DIR/head.txt" | sed -nE 's/^[Xx]-[Jj]ob: ([a-f0-9]+)$/\1/p')
      problem=$(print_label)
      curl -s -m 10 -o /dev/null -H 'Content-Type: application/json' -d "{\"id\":\"$id\",\"job\":\"$job\",\"error\":\"$problem\"}" "$SERVER/api/printer/done"
    elif [ "$code" != 204 ]; then
      sleep 3
    fi
  done
}

case "${1:-setup}" in
  setup) setup ;;
  remove) remove ;;
  run) run ;;
  *) echo "Use: setup, remove or run"; exit 1 ;;
esac
