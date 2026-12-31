const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("whatsflowDesktop", {
  isDesktop: true,
  platform: process.platform,
  openExternal: (url) => ipcRenderer.invoke("whatsflow:open-external", String(url || "")),
  saveExportFile: (filename, base64Data, mimeType) =>
    ipcRenderer.invoke("whatsflow:save-export-file", { filename, base64Data, mimeType }),
});
