export type ExportCellValue = string | number | boolean | null | undefined;

export interface ExportColumn<T = unknown> {
  header: string;
  accessor(row: T): ExportCellValue;
  width?: number;
}

export interface ExportDataset<T = unknown> {
  title: string;
  subtitle?: string;
  filenameBase: string;
  sheetName?: string;
  columns: ExportColumn<T>[];
  rows: T[];
}

export type ExportFormat = "csv" | "excel" | "pdf";

function normalizeValue(val: string | number | boolean | null | undefined): string {
  if (val === null || val === undefined) return "";
  if (typeof val === "boolean") return val ? "Yes" : "No";
  return String(val);
}

function triggerDownload(blob: Blob, filename: string) {
  if (typeof window !== "undefined") {
    const w = window as unknown as {
      whatsflowDesktop?: {
        isDesktop?: boolean;
        saveExportFile?: (fn: string, b64: string, mime: string) => Promise<unknown>;
      };
      Capacitor?: {
        isNativePlatform?: () => boolean;
        Plugins?: {
          Filesystem?: {
            writeFile?: (opts: { path: string; data: string; directory: string }) => Promise<{ uri?: string }>;
          };
          Share?: {
            share?: (opts: { title?: string; url?: string; dialogTitle?: string }) => Promise<unknown>;
          };
        };
      };
    };

    if (w.whatsflowDesktop?.isDesktop && w.whatsflowDesktop.saveExportFile) {
      const reader = new FileReader();
      reader.onloadend = () => {
        const res = typeof reader.result === "string" ? reader.result : "";
        const b64 = res.includes(",") ? res.split(",")[1] : res;
        if (b64) {
          void w.whatsflowDesktop?.saveExportFile?.(filename, b64, blob.type || "application/octet-stream");
        }
      };
      reader.readAsDataURL(blob);
      return;
    }

    if (
      w.Capacitor?.isNativePlatform?.() &&
      w.Capacitor.Plugins?.Filesystem?.writeFile &&
      w.Capacitor.Plugins?.Share?.share
    ) {
      const reader = new FileReader();
      reader.onloadend = async () => {
        try {
          const res = typeof reader.result === "string" ? reader.result : "";
          const b64 = res.includes(",") ? res.split(",")[1] : res;
          if (!b64) return;
          const written = await w.Capacitor!.Plugins!.Filesystem!.writeFile!({
            path: filename,
            data: b64,
            directory: "CACHE",
          });
          if (written?.uri) {
            await w.Capacitor!.Plugins!.Share!.share!({
              title: filename,
              url: written.uri,
              dialogTitle: "Save or Share Export",
            });
          }
        } catch {
          // ignore share errors
        }
      };
      reader.readAsDataURL(blob);
      return;
    }
  }

  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function safeFilename(base: string, ext: string): string {
  const stamp = new Date().toISOString().slice(0, 10);
  const cleaned = (base || "whatsflow_export")
    .toLowerCase()
    .replace(/[^a-z0-9_-]+/g, "_")
    .replace(/^_+|_+$/g, "");
  return `${cleaned || "whatsflow_export"}_${stamp}.${ext}`;
}

export function csvEscape(value: string | number | boolean | null | undefined): string {
  let s = normalizeValue(value);
  if (/^[=+\-@\t\r]/.test(s)) s = `'${s}`;
  return `"${s.replace(/"/g, '""')}"`;
}

export function exportDatasetToCsv<T>(dataset: ExportDataset<T>) {
  const headers = dataset.columns.map((c) => csvEscape(c.header));
  const body = dataset.rows.map((row) =>
    dataset.columns.map((col) => csvEscape(col.accessor(row))).join(",")
  );
  const csvContent = "\uFEFF" + [headers.join(","), ...body].join("\r\n");
  const blob = new Blob([csvContent], { type: "text/csv;charset=utf-8;" });
  triggerDownload(blob, safeFilename(dataset.filenameBase, "csv"));
}

// ============================================================================
// Pure Browser OOXML (.xlsx) Builder (Valid Store-Mode ZIP + SpreadsheetML)
// ============================================================================

function escapeXml(raw: string): string {
  return raw
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&apos;")
    // Strip XML-illegal control characters except \t, \n, \r
    .replace(/[\u0000-\u0008\u000B\u000C\u000E-\u001F]/g, " ");
}

function colIndexToLetters(idx: number): string {
  let n = idx + 1;
  let out = "";
  while (n > 0) {
    const rem = (n - 1) % 26;
    out = String.fromCharCode(65 + rem) + out;
    n = Math.floor((n - 1) / 26);
  }
  return out;
}

const CRC32_TABLE = (() => {
  const tbl = new Uint32Array(256);
  for (let i = 0; i < 256; i++) {
    let c = i;
    for (let k = 0; k < 8; k++) {
      c = (c & 1) !== 0 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
    }
    tbl[i] = c >>> 0;
  }
  return tbl;
})();

function crc32(bytes: Uint8Array): number {
  let c = 0xffffffff;
  for (let i = 0; i < bytes.length; i++) {
    c = CRC32_TABLE[(c ^ bytes[i]) & 0xff] ^ (c >>> 8);
  }
  return (c ^ 0xffffffff) >>> 0;
}

function buildZipStore(entries: Array<{ name: string; content: string }>): Uint8Array {
  const encoder = new TextEncoder();
  const now = new Date();
  const dosTime =
    ((now.getHours() & 0x1f) << 11) |
    ((now.getMinutes() & 0x3f) << 5) |
    ((now.getSeconds() >> 1) & 0x1f);
  const dosDate =
    (((Math.max(1980, now.getFullYear()) - 1980) & 0x7f) << 9) |
    (((now.getMonth() + 1) & 0x0f) << 5) |
    (now.getDate() & 0x1f);

  const localParts: Uint8Array[] = [];
  const centralParts: Uint8Array[] = [];
  let offset = 0;

  for (const entry of entries) {
    const nameBytes = encoder.encode(entry.name);
    const dataBytes = encoder.encode(entry.content);
    const crc = crc32(dataBytes);

    const local = new Uint8Array(30 + nameBytes.length);
    const lv = new DataView(local.buffer);
    lv.setUint32(0, 0x04034b50, true);
    lv.setUint16(4, 20, true); // version needed
    lv.setUint16(6, 0x0800, true); // UTF-8 filename flag
    lv.setUint16(8, 0, true); // store (no compression)
    lv.setUint16(10, dosTime, true);
    lv.setUint16(12, dosDate, true);
    lv.setUint32(14, crc, true);
    lv.setUint32(18, dataBytes.length, true);
    lv.setUint32(22, dataBytes.length, true);
    lv.setUint16(26, nameBytes.length, true);
    lv.setUint16(28, 0, true);
    local.set(nameBytes, 30);

    const central = new Uint8Array(46 + nameBytes.length);
    const cv = new DataView(central.buffer);
    cv.setUint32(0, 0x02014b50, true);
    cv.setUint16(4, 20, true);
    cv.setUint16(6, 20, true);
    cv.setUint16(8, 0x0800, true);
    cv.setUint16(10, 0, true);
    cv.setUint16(12, dosTime, true);
    cv.setUint16(14, dosDate, true);
    cv.setUint32(16, crc, true);
    cv.setUint32(20, dataBytes.length, true);
    cv.setUint32(24, dataBytes.length, true);
    cv.setUint16(28, nameBytes.length, true);
    cv.setUint16(30, 0, true);
    cv.setUint16(32, 0, true);
    cv.setUint16(34, 0, true);
    cv.setUint16(36, 0, true);
    cv.setUint32(38, 0, true);
    cv.setUint32(42, offset, true);
    central.set(nameBytes, 46);

    localParts.push(local, dataBytes);
    centralParts.push(central);
    offset += local.length + dataBytes.length;
  }

  let centralSize = 0;
  for (const cp of centralParts) centralSize += cp.length;

  const eocd = new Uint8Array(22);
  const ev = new DataView(eocd.buffer);
  ev.setUint32(0, 0x06054b50, true);
  ev.setUint16(4, 0, true);
  ev.setUint16(6, 0, true);
  ev.setUint16(8, entries.length, true);
  ev.setUint16(10, entries.length, true);
  ev.setUint32(12, centralSize, true);
  ev.setUint32(16, offset, true);
  ev.setUint16(20, 0, true);

  const total = offset + centralSize + eocd.length;
  const out = new Uint8Array(total);
  let pos = 0;
  for (const lp of localParts) {
    out.set(lp, pos);
    pos += lp.length;
  }
  for (const cp of centralParts) {
    out.set(cp, pos);
    pos += cp.length;
  }
  out.set(eocd, pos);
  return out;
}

export function exportDatasetToExcel<T>(dataset: ExportDataset<T>) {
  const sheetTitle = (dataset.sheetName || dataset.title || "Export")
    .replace(/[\\/*?:[\]]/g, " ")
    .trim()
    .slice(0, 31) || "Export";

  // Auto-calculate sensible column widths from header + sample cells
  const colWidths = dataset.columns.map((col, idx) => {
    let maxLen = col.header.length;
    for (let i = 0; i < Math.min(dataset.rows.length, 200); i++) {
      const len = normalizeValue(col.accessor(dataset.rows[i])).length;
      if (len > maxLen) maxLen = len;
    }
    const base = col.width ? Math.round(col.width * 1.4) : maxLen + 4;
    return Math.min(55, Math.max(12, base, idx === 0 ? 12 : 14));
  });

  const colsXml = colWidths
    .map((w, i) => `<col min="${i + 1}" max="${i + 1}" width="${w}" customWidth="1"/>`)
    .join("");

  const headerCells = dataset.columns
    .map((col, cIdx) => {
      const ref = `${colIndexToLetters(cIdx)}1`;
      return `<c r="${ref}" t="inlineStr" s="1"><is><t>${escapeXml(col.header)}</t></is></c>`;
    })
    .join("");

  const rowXmlParts: string[] = [`<row r="1" ht="22" customHeight="1">${headerCells}</row>`];

  dataset.rows.forEach((row, rIdx) => {
    const excelRow = rIdx + 2;
    const cells = dataset.columns
      .map((col, cIdx) => {
        const ref = `${colIndexToLetters(cIdx)}${excelRow}`;
        const raw = col.accessor(row);
        if (typeof raw === "number" && Number.isFinite(raw)) {
          return `<c r="${ref}" s="2"><v>${raw}</v></c>`;
        }
        let str = normalizeValue(raw);
        if (/^[=+\-@\t\r]/.test(str)) str = `'${str}`;
        return `<c r="${ref}" t="inlineStr" s="2"><is><t xml:space="preserve">${escapeXml(str)}</t></is></c>`;
      })
      .join("");
    rowXmlParts.push(`<row r="${excelRow}">${cells}</row>`);
  });

  const lastCol = colIndexToLetters(Math.max(0, dataset.columns.length - 1));
  const lastRow = dataset.rows.length + 1;

  const sheetXml = `<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">
  <sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/></sheetView></sheetViews>
  <sheetFormatPr defaultRowHeight="18"/>
  <cols>${colsXml}</cols>
  <sheetData>${rowXmlParts.join("")}</sheetData>
  <autoFilter ref="A1:${lastCol}${lastRow}"/>
</worksheet>`;

  const stylesXml = `<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">
  <fonts count="2">
    <font><sz val="11"/><name val="Calibri"/></font>
    <font><b/><sz val="11"/><color rgb="FFFFFFFF"/><name val="Calibri"/></font>
  </fonts>
  <fills count="3">
    <fill><patternFill patternType="none"/></fill>
    <fill><patternFill patternType="gray125"/></fill>
    <fill><patternFill patternType="solid"><fgColor rgb="FF0F766E"/></patternFill></fill>
  </fills>
  <borders count="2">
    <border><left/><right/><top/><bottom/><diagonal/></border>
    <border><left style="thin"><color rgb="FFE2E8F0"/></left><right style="thin"><color rgb="FFE2E8F0"/></right><top style="thin"><color rgb="FFE2E8F0"/></top><bottom style="thin"><color rgb="FFE2E8F0"/></bottom></border>
  </borders>
  <cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>
  <cellXfs count="3">
    <xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>
    <xf numFmtId="0" fontId="1" fillId="2" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1"><alignment vertical="center" wrapText="1"/></xf>
    <xf numFmtId="0" fontId="0" fillId="0" borderId="1" xfId="0" applyBorder="1"><alignment vertical="top" wrapText="1"/></xf>
  </cellXfs>
</styleSheet>`;

  const workbookXml = `<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">
  <sheets><sheet name="${escapeXml(sheetTitle)}" sheetId="1" r:id="rId1"/></sheets>
</workbook>`;

  const workbookRelsXml = `<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>
  <Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>
</Relationships>`;

  const rootRelsXml = `<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>
</Relationships>`;

  const contentTypesXml = `<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
  <Default Extension="xml" ContentType="application/xml"/>
  <Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>
  <Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>
  <Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>
</Types>`;

  const zipBytes = buildZipStore([
    { name: "[Content_Types].xml", content: contentTypesXml },
    { name: "_rels/.rels", content: rootRelsXml },
    { name: "xl/workbook.xml", content: workbookXml },
    { name: "xl/_rels/workbook.xml.rels", content: workbookRelsXml },
    { name: "xl/styles.xml", content: stylesXml },
    { name: "xl/worksheets/sheet1.xml", content: sheetXml },
  ]);

  const blob = new Blob([zipBytes.buffer as ArrayBuffer], {
    type: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
  });
  triggerDownload(blob, safeFilename(dataset.filenameBase, "xlsx"));
}

// ============================================================================
// Pure Browser Vector PDF 1.4 Report Builder (Landscape/Portrait Auto-Fit)
// ============================================================================

function toPdfAscii(raw: string): string {
  const clean = raw
    .replace(/\u20A6/g, "NGN ")
    .replace(/[\u2018\u2019]/g, "'")
    .replace(/[\u201C\u201D]/g, '"')
    .replace(/[\u2013\u2014]/g, "-")
    .replace(/\u2026/g, "...")
    .replace(/\u00B7/g, "|")
    .replace(/[\r\n]+/g, " ")
    .replace(/[^\x20-\x7E]/g, "?");
  return clean.replace(/\\/g, "\\\\").replace(/\(/g, "\\(").replace(/\)/g, "\\)");
}

function wrapText(raw: string, maxChars: number): string[] {
  const clean = raw
    .replace(/\u20A6/g, "NGN ")
    .replace(/[\u2018\u2019]/g, "'")
    .replace(/[\u201C\u201D]/g, '"')
    .replace(/[\u2013\u2014]/g, "-")
    .replace(/\u2026/g, "...")
    .replace(/\u00B7/g, "|")
    .replace(/[\r\n]+/g, " ")
    .replace(/[^\x20-\x7E]/g, "?")
    .trim();
  if (!clean) return [""];
  const limit = Math.max(6, maxChars);
  const words = clean.split(/\s+/);
  const lines: string[] = [];
  let current = "";
  for (const w of words) {
    if (!current) {
      if (w.length <= limit) {
        current = w;
      } else {
        for (let i = 0; i < w.length; i += limit) {
          lines.push(w.slice(i, i + limit));
        }
      }
    } else if (current.length + 1 + w.length <= limit) {
      current += " " + w;
    } else {
      lines.push(current);
      if (w.length <= limit) {
        current = w;
      } else {
        current = "";
        for (let i = 0; i < w.length; i += limit) {
          lines.push(w.slice(i, i + limit));
        }
      }
    }
  }
  if (current) lines.push(current);
  return lines.slice(0, 6);
}

export function exportDatasetToPdf<T>(dataset: ExportDataset<T>) {
  // Use A4 Landscape when > 4 columns so tables remain crisp and uncrowded
  const landscape = dataset.columns.length > 4;
  const pageW = landscape ? 842 : 595;
  const pageH = landscape ? 595 : 842;
  const margin = 32;
  const usableW = pageW - margin * 2;

  const weights = dataset.columns.map((c) => Math.max(1, c.width || Math.min(3.5, Math.max(1, c.header.length / 8))));
  const weightSum = weights.reduce((a, b) => a + b, 0);
  const colWidthsPt = weights.map((w) => (w / weightSum) * usableW);

  const fontSize = dataset.columns.length >= 8 ? 7.5 : 8.5;
  const lineH = fontSize + 3.2;
  const charW = fontSize * 0.52;
  const headerBandH = 22;
  const generatedStr = `Generated ${new Date().toLocaleString()} | ${dataset.rows.length} record(s)`;

  const pageStreams: string[] = [];
  let rowCursor = 0;

  // Always emit at least 1 page even if dataset.rows is empty
  do {
    const cmds: string[] = [];

    // Header Title Banner on top
    const topY = pageH - margin;
    cmds.push(`0.059 0.463 0.431 rg`);
    cmds.push(`${margin} ${topY - 38} ${usableW} 38 re f`);
    cmds.push(`1 1 1 rg`);
    cmds.push(`BT /F2 12 Tf ${margin + 12} ${topY - 17} Td (${toPdfAscii(dataset.title)}) Tj ET`);
    const sub = dataset.subtitle ? `${dataset.subtitle} | ${generatedStr}` : generatedStr;
    cmds.push(`0.88 0.96 0.95 rg`);
    cmds.push(`BT /F1 8 Tf ${margin + 12} ${topY - 30} Td (${toPdfAscii(sub)}) Tj ET`);

    let y = topY - 50;

    // Table Header Row
    cmds.push(`0.118 0.161 0.231 rg`);
    cmds.push(`${margin} ${y - headerBandH} ${usableW} ${headerBandH} re f`);
    cmds.push(`1 1 1 rg`);
    let hx = margin;
    dataset.columns.forEach((col, i) => {
      const cw = colWidthsPt[i];
      const maxCh = Math.floor((cw - 8) / charW);
      const label = wrapText(col.header, maxCh)[0] || "";
      cmds.push(`BT /F2 ${fontSize} Tf ${hx + 4} ${y - 14} Td (${toPdfAscii(label)}) Tj ET`);
      hx += cw;
    });
    y -= headerBandH;

    // Data Rows
    const bottomLimit = margin + 26;
    if (dataset.rows.length === 0) {
      cmds.push(`0.4 0.45 0.5 rg`);
      cmds.push(`BT /F1 9 Tf ${margin + 10} ${y - 20} Td (No records to display.) Tj ET`);
    } else {
      let alt = false;
      while (rowCursor < dataset.rows.length) {
        const row = dataset.rows[rowCursor];
        const cellLines = dataset.columns.map((col, i) => {
          const maxCh = Math.floor((colWidthsPt[i] - 8) / charW);
          return wrapText(normalizeValue(col.accessor(row)), maxCh);
        });
        const maxLines = Math.max(1, ...cellLines.map((l) => l.length));
        const rowH = maxLines * lineH + 8;
        if (y - rowH < bottomLimit) {
          break;
        }
        if (alt) {
          cmds.push(`0.965 0.975 0.988 rg`);
          cmds.push(`${margin} ${y - rowH} ${usableW} ${rowH} re f`);
        }
        cmds.push(`0.86 0.89 0.92 RG 0.4 w ${margin} ${y - rowH} m ${margin + usableW} ${y - rowH} l S`);
        cmds.push(`0.08 0.11 0.16 rg`);

        let cx = margin;
        cellLines.forEach((lines, i) => {
          lines.forEach((line, lIdx) => {
            const textY = y - 11 - lIdx * lineH;
            cmds.push(`BT /F1 ${fontSize} Tf ${cx + 4} ${textY.toFixed(1)} Td (${toPdfAscii(line)}) Tj ET`);
          });
          cx += colWidthsPt[i];
        });

        y -= rowH;
        rowCursor += 1;
        alt = !alt;
      }
    }

    pageStreams.push(cmds.join("\n"));
  } while (rowCursor < dataset.rows.length);

  // Add page footer with total pages
  const totalPages = pageStreams.length;
  const finalizedStreams = pageStreams.map((stream, idx) => {
    const footer = `\n0.45 0.5 0.56 rg\nBT /F1 8 Tf ${margin} 16 Td (WhatsFlow AI Export) Tj ET\nBT /F1 8 Tf ${pageW - margin - 62} 16 Td (Page ${idx + 1} of ${totalPages}) Tj ET`;
    return stream + footer;
  });

  // Assemble PDF 1.4 Objects with exact byte offsets
  const encoder = new TextEncoder();
  const objects: string[] = [];
  // Obj 1: Catalog, Obj 2: Pages, Obj 3: F1 Helvetica, Obj 4: F2 Helvetica-Bold
  const pageObjNums: number[] = [];
  const nextObjStart = 5;
  finalizedStreams.forEach((_, idx) => {
    pageObjNums.push(nextObjStart + idx * 2);
  });

  objects.push(`1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n`);
  objects.push(
    `2 0 obj\n<< /Type /Pages /Kids [${pageObjNums.map((n) => `${n} 0 R`).join(" ")}] /Count ${pageObjNums.length} >>\nendobj\n`
  );
  objects.push(`3 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>\nendobj\n`);
  objects.push(`4 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>\nendobj\n`);

  finalizedStreams.forEach((content, idx) => {
    const pageNumObj = nextObjStart + idx * 2;
    const contentNumObj = pageNumObj + 1;
    const contentLen = encoder.encode(content).length;
    objects.push(
      `${pageNumObj} 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 ${pageW} ${pageH}] /Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> /Contents ${contentNumObj} 0 R >>\nendobj\n`
    );
    objects.push(`${contentNumObj} 0 obj\n<< /Length ${contentLen} >>\nstream\n${content}\nendstream\nendobj\n`);
  });

  const chunks: Uint8Array[] = [encoder.encode("%PDF-1.4\n")];
  const offsets: number[] = [0];
  let byteCursor = chunks[0].length;
  for (const objStr of objects) {
    offsets.push(byteCursor);
    const b = encoder.encode(objStr);
    chunks.push(b);
    byteCursor += b.length;
  }

  const xrefOffset = byteCursor;
  const xrefLines = [`xref\n0 ${objects.length + 1}\n0000000000 65535 f \n`];
  for (let i = 1; i < offsets.length; i++) {
    xrefLines.push(`${String(offsets[i]).padStart(10, "0")} 00000 n \n`);
  }
  const trailer = `trailer\n<< /Size ${objects.length + 1} /Root 1 0 R >>\nstartxref\n${xrefOffset}\n%%EOF\n`;
  chunks.push(encoder.encode(xrefLines.join("") + trailer));

  const totalLen = chunks.reduce((sum, c) => sum + c.length, 0);
  const pdfBytes = new Uint8Array(totalLen);
  let pos = 0;
  for (const c of chunks) {
    pdfBytes.set(c, pos);
    pos += c.length;
  }

  const blob = new Blob([pdfBytes.buffer as ArrayBuffer], { type: "application/pdf" });
  triggerDownload(blob, safeFilename(dataset.filenameBase, "pdf"));
}

export function runDatasetExport<T>(dataset: ExportDataset<T>, format: ExportFormat) {
  if (format === "csv") exportDatasetToCsv(dataset);
  else if (format === "excel") exportDatasetToExcel(dataset);
  else exportDatasetToPdf(dataset);
}
