#!/bin/bash
# Stops the automatic AirCast services and removes them from login.
for s in api worker indexer; do
  launchctl unload "$HOME/Library/LaunchAgents/com.aircast.$s.plist" 2>/dev/null || true
  rm -f "$HOME/Library/LaunchAgents/com.aircast.$s.plist"
done
echo "Automatic start removed."
