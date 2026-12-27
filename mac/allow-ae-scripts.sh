#!/bin/bash
# After Effects lets a panel write files and reach the network only while "Allow
# Scripts to Write Files and Access Network" is on; without it the panel cannot
# read precomps, solids, text or shape layers. A script cannot switch it on from
# inside, so this sets it in every version's settings - the same as ticking the
# box. After Effects must be closed: it writes its settings when it quits.
# Runs as the person who uses After Effects (install-mac.sh, install-effect.sh).
export LC_ALL=C         # these files are not always UTF-8, and sed stops at a byte that is not
KEY=Pref_SCRIPTING_FILE_NETWORK_SECURITY
for f in "$HOME/Library/Preferences/Adobe/After Effects"*/*/"Adobe After Effects "*" Prefs.txt" \
         "$HOME/Library/Preferences/Adobe/After Effects"*/*/"Adobe After Effects "*" Prefs-indep-general.txt"; do
  [ -f "$f" ] || continue
  if grep -q "\"$KEY\" = \"0\"" "$f" 2>/dev/null; then
    sed -i '' "s/\"$KEY\" = \"0\"/\"$KEY\" = \"1\"/" "$f" && echo "Allowed scripts to write files: $f"
  elif [[ "$f" == *indep-general.txt ]] && ! grep -q "$KEY" "$f" 2>/dev/null; then
    printf '\n["Main Pref Section"]\n\t"%s" = "1"\n' "$KEY" >> "$f" && echo "Allowed scripts to write files: $f"
  fi
done
exit 0
