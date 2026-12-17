// ClipCast desktop shell. Thin on purpose: it only loads the ClipCast web app that is
// already running (started the normal way, via the Mac/Windows installer) and adds
// native file drag-out, which a browser tab cannot do. No video, licence, database
// or publishing logic lives here; all of that stays in the existing AirCast backend.
const { app, BrowserWindow, ipcMain, nativeImage } = require("electron");
const path = require("path");

const AIRCAST_URL = process.env.AIRCAST_URL || "http://localhost:8000";
const FALLBACK_ICON = path.join(__dirname, "assets", "clip-icon.png");

function createWindow() {
  const win = new BrowserWindow({
    width: 1360,
    height: 860,
    title: "ClipCast",
    webPreferences: {
      preload: path.join(__dirname, "preload.js"),
      contextIsolation: true,
      nodeIntegration: false,
    },
  });
  win.loadURL(AIRCAST_URL);
}

ipcMain.on("aircast:start-drag", (event, { filePath, iconDataUrl }) => {
  let icon = iconDataUrl ? nativeImage.createFromDataURL(iconDataUrl) : nativeImage.createEmpty();
  if (icon.isEmpty()) icon = nativeImage.createFromPath(FALLBACK_ICON);
  event.sender.startDrag({ file: filePath, icon });
});

app.whenReady().then(() => {
  createWindow();
  app.on("activate", () => { if (BrowserWindow.getAllWindows().length === 0) createWindow(); });
});
app.on("window-all-closed", () => { if (process.platform !== "darwin") app.quit(); });
