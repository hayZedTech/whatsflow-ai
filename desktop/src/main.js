const { app, BrowserWindow, Menu, dialog, ipcMain, session, shell } = require("electron");
const path = require("path");
const fs = require("fs");

const LIVE_URL = process.env.WHATSFLOW_APP_URL || "https://whatsflow-ai-auto.vercel.app";
let mainWindow = null;

const gotLock = app.requestSingleInstanceLock();
if (!gotLock) {
  app.quit();
} else {
  app.on("second-instance", () => {
    if (mainWindow) {
      if (mainWindow.isMinimized()) mainWindow.restore();
      mainWindow.focus();
    }
  });
}

function isAllowedInWindow(rawUrl) {
  try {
    const parsed = new URL(rawUrl);
    if (parsed.protocol === "file:") return true;
    const h = parsed.hostname.toLowerCase();
    return (
      h === "whatsflow-ai-auto.vercel.app" ||
      h.endsWith(".vercel.app") ||
      h === "localhost" ||
      h === "127.0.0.1"
    );
  } catch {
    return false;
  }
}

function createWindow() {
  const iconPath = path.join(__dirname, "../build/icon.ico");
  mainWindow = new BrowserWindow({
    width: 1280,
    height: 840,
    minWidth: 920,
    minHeight: 640,
    title: "WhatsFlow AI",
    backgroundColor: "#0f172a",
    icon: fs.existsSync(iconPath) ? iconPath : undefined,
    autoHideMenuBar: true,
    webPreferences: {
      preload: path.join(__dirname, "preload.js"),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
    },
  });

  // Clean minimal menu with Reload / Toggle DevTools / Clear Cache
  const menu = Menu.buildFromTemplate([
    {
      label: "WhatsFlow",
      submenu: [
        { label: "Reload", accelerator: "CmdOrCtrl+R", click: () => mainWindow && mainWindow.reload() },
        { label: "Home Dashboard", click: () => mainWindow && mainWindow.loadURL(LIVE_URL) },
        { type: "separator" },
        { role: "quit" },
      ],
    },
    { role: "editMenu" },
    { role: "viewMenu" },
  ]);
  Menu.setApplicationMenu(menu);

  // Grant microphone & media permissions for voice notes & catalog photos
  session.defaultSession.setPermissionRequestHandler((_wc, permission, callback) => {
    const allowed = new Set(["media", "microphone", "notifications", "clipboard-read", "clipboard-sanitized-write"]);
    callback(allowed.has(permission));
  });

  // Route wa.me, mailto:, and external sites to default OS browser cleanly
  mainWindow.webContents.setWindowOpenHandler(({ url }) => {
    if (isAllowedInWindow(url)) {
      return { action: "allow" };
    }
    shell.openExternal(url).catch(() => {});
    return { action: "deny" };
  });

  mainWindow.webContents.on("will-navigate", (event, url) => {
    if (!isAllowedInWindow(url)) {
      event.preventDefault();
      shell.openExternal(url).catch(() => {});
    }
  });

  mainWindow.webContents.on("did-fail-load", (_event, errorCode, _desc, validatedUrl, isMainFrame) => {
    if (!isMainFrame || errorCode === -3) return;
    if (validatedUrl && validatedUrl.startsWith("file:")) return;
    mainWindow.loadFile(path.join(__dirname, "offline.html")).catch(() => {});
  });

  mainWindow.loadURL(LIVE_URL).catch(() => {
    mainWindow.loadFile(path.join(__dirname, "offline.html")).catch(() => {});
  });
}

ipcMain.handle("whatsflow:open-external", async (_evt, rawUrl) => {
  try {
    const u = new URL(String(rawUrl || ""));
    if (["https:", "http:", "mailto:", "tel:"].includes(u.protocol)) {
      await shell.openExternal(u.toString());
    }
  } catch {
    // ignore malformed URL
  }
});

ipcMain.handle("whatsflow:save-export-file", async (_evt, payload) => {
  const filename = path.basename(String(payload?.filename || "whatsflow_export.csv"));
  const b64 = String(payload?.base64Data || "");
  if (!b64) return { ok: false };
  const ext = path.extname(filename).replace(".", "").toLowerCase();
  const { canceled, filePath } = await dialog.showSaveDialog(mainWindow, {
    title: "Save WhatsFlow Export",
    defaultPath: path.join(app.getPath("downloads"), filename),
    filters: ext ? [{ name: `${ext.toUpperCase()} File`, extensions: [ext] }] : undefined,
  });
  if (canceled || !filePath) return { ok: false, canceled: true };
  fs.writeFileSync(filePath, Buffer.from(b64, "base64"));
  shell.showItemInFolder(filePath);
  return { ok: true, filePath };
});

app.whenReady().then(() => {
  createWindow();
  app.on("activate", () => {
    if (BrowserWindow.getAllWindows().length === 0) createWindow();
  });
});

app.on("window-all-closed", () => {
  if (process.platform !== "darwin") app.quit();
});
