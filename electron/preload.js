const { contextBridge, ipcRenderer } = require("electron");

// Exposes window.aircastElectron in the AirCast web app running inside this shell.
// Exports.tsx feature-detects this and only then shows the "Drag to FCP" control.
contextBridge.exposeInMainWorld("aircastElectron", {
  startDrag: (filePath, iconDataUrl) => ipcRenderer.send("aircast:start-drag", { filePath, iconDataUrl }),
});
