# AirCast desktop shell (optional)

AirCast itself stays browser-based: install and run it exactly as before with
`Install_AirCast_Mac.command` / `Install_AirCast_Windows.bat` in the `aircast`
folder, and use it in Chrome, Safari or Edge as normal. Nothing about that changes.

This folder is a **separate, optional** extra for editors who want to drag a
finished AirCast export straight onto Final Cut Pro's timeline (or into Finder)
instead of clicking Download first. A browser tab cannot do that; this thin
Electron window can, because it is a real desktop app.

It has no video processing, licensing, or publishing code of its own. It only
opens a window pointed at your already-running AirCast (`http://localhost:8000`
by default) and adds one feature: native file drag-out on ready exports.

## Try it without building an installer
```
cd electron
npm install
npm start
```
AirCast must already be running (open `http://localhost:8000` in a normal
browser first to confirm it is up) before you launch this.

## Build a double-clickable app
```
npm run dist
```
Produces a `.dmg` (Mac) or installer (Windows) in `electron/dist`. This is
unsigned; on first run Mac may show a Gatekeeper warning (right-click > Open).

## Point it at a different AirCast
```
AIRCAST_URL=http://localhost:9000 npm start
```

## Not done yet
- Not code-signed or notarized for Mac Gatekeeper.
- Not tested with a real AirCast backend, a real export, or a real FCP drop.
- Auto-launching AirCast's own backend from inside Electron \u2014 this shell
  assumes it is already running, same as opening it in a browser would.
