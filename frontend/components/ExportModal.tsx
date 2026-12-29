"use client";

import React, { useEffect, useState } from "react";
import { ExportDataset, ExportFormat, runDatasetExport } from "@/lib/exportUtils";

interface ExportModalProps<T = unknown> {
  open: boolean;
  dataset: ExportDataset<T> | null;
  onClose: () => void;
  onExported?: (format: ExportFormat, rowCount: number) => void;
}

export default function ExportModal<T>({
  open,
  dataset,
  onClose,
  onExported,
}: ExportModalProps<T>) {
  const [busyFormat, setBusyFormat] = useState<ExportFormat | null>(null);
  const [errorMsg, setErrorMsg] = useState("");

  useEffect(() => {
    if (!open) return;
    function onKey(e: KeyboardEvent) {
      if (e.key === "Escape" && !busyFormat) {
        onClose();
      }
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, busyFormat, onClose]);

  if (!open || !dataset) return null;

  function handleSelectFormat(format: ExportFormat) {
    if (!dataset || busyFormat) return;
    setErrorMsg("");
    setBusyFormat(format);
    try {
      runDatasetExport(dataset, format);
      onExported?.(format, dataset.rows.length);
      onClose();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Could not generate export file.");
    } finally {
      setBusyFormat(null);
    }
  }

  return (
    <div
      className="fixed inset-0 z-50 bg-black/60 backdrop-blur-[2px] flex items-center justify-center p-4"
      onClick={() => !busyFormat && onClose()}
    >
      <div
        onClick={(e) => e.stopPropagation()}
        className="w-full max-w-md rounded-2xl bg-white dark:bg-slate-900 border border-gray-200 dark:border-slate-800 shadow-2xl p-5 space-y-4 animate-modal-pop"
      >
        <div className="flex items-start justify-between gap-3">
          <div className="min-w-0">
            <h3 className="text-sm sm:text-base font-extrabold text-gray-900 dark:text-white truncate">
              Export {dataset.title}
            </h3>
            <p className="text-xs text-gray-500 dark:text-slate-400 mt-0.5">
              Choose your preferred file format to download{" "}
              <span className="font-bold text-gray-800 dark:text-slate-200">
                {dataset.rows.length} {dataset.rows.length === 1 ? "record" : "records"}
              </span>
              .
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="text-gray-400 hover:text-gray-700 dark:hover:text-white font-bold text-sm cursor-pointer shrink-0"
          >
            Close
          </button>
        </div>

        {errorMsg && (
          <div className="rounded-xl bg-rose-50 dark:bg-rose-950/40 border border-rose-200 dark:border-rose-800 px-3 py-2 text-xs text-rose-700 dark:text-rose-200">
            {errorMsg}
          </div>
        )}

        <div className="space-y-2.5">
          <button
            type="button"
            disabled={Boolean(busyFormat)}
            onClick={() => handleSelectFormat("pdf")}
            className="w-full text-left flex items-center justify-between gap-3 p-3.5 rounded-xl border border-gray-200 dark:border-slate-700 hover:border-rose-400 dark:hover:border-rose-500/60 hover:bg-rose-50/50 dark:hover:bg-rose-950/20 transition cursor-pointer disabled:opacity-60"
          >
            <div className="flex items-center gap-3 min-w-0">
              <span className="w-10 h-10 rounded-xl bg-rose-100 dark:bg-rose-950/60 text-rose-700 dark:text-rose-300 font-black text-xs flex items-center justify-center shrink-0">
                PDF
              </span>
              <div className="min-w-0">
                <div className="text-xs sm:text-sm font-extrabold text-gray-900 dark:text-white">
                  PDF Report (.pdf)
                </div>
                <div className="text-[11px] text-gray-500 dark:text-slate-400">
                  Formatted multi-page report ready to print, archive, or share.
                </div>
              </div>
            </div>
            <span className="text-xs font-bold text-rose-600 dark:text-rose-400 shrink-0">
              {busyFormat === "pdf" ? "Exporting..." : "Download"}
            </span>
          </button>

          <button
            type="button"
            disabled={Boolean(busyFormat)}
            onClick={() => handleSelectFormat("excel")}
            className="w-full text-left flex items-center justify-between gap-3 p-3.5 rounded-xl border border-gray-200 dark:border-slate-700 hover:border-emerald-400 dark:hover:border-emerald-500/60 hover:bg-emerald-50/50 dark:hover:bg-emerald-950/20 transition cursor-pointer disabled:opacity-60"
          >
            <div className="flex items-center gap-3 min-w-0">
              <span className="w-10 h-10 rounded-xl bg-emerald-100 dark:bg-emerald-950/60 text-emerald-700 dark:text-emerald-300 font-black text-xs flex items-center justify-center shrink-0">
                XLSX
              </span>
              <div className="min-w-0">
                <div className="text-xs sm:text-sm font-extrabold text-gray-900 dark:text-white">
                  Excel Workbook (.xlsx)
                </div>
                <div className="text-[11px] text-gray-500 dark:text-slate-400">
                  Native Excel spreadsheet with styled headers and auto-sized columns.
                </div>
              </div>
            </div>
            <span className="text-xs font-bold text-emerald-600 dark:text-emerald-400 shrink-0">
              {busyFormat === "excel" ? "Exporting..." : "Download"}
            </span>
          </button>

          <button
            type="button"
            disabled={Boolean(busyFormat)}
            onClick={() => handleSelectFormat("csv")}
            className="w-full text-left flex items-center justify-between gap-3 p-3.5 rounded-xl border border-gray-200 dark:border-slate-700 hover:border-indigo-400 dark:hover:border-indigo-500/60 hover:bg-indigo-50/50 dark:hover:bg-indigo-950/20 transition cursor-pointer disabled:opacity-60"
          >
            <div className="flex items-center gap-3 min-w-0">
              <span className="w-10 h-10 rounded-xl bg-indigo-100 dark:bg-indigo-950/60 text-indigo-700 dark:text-indigo-300 font-black text-xs flex items-center justify-center shrink-0">
                CSV
              </span>
              <div className="min-w-0">
                <div className="text-xs sm:text-sm font-extrabold text-gray-900 dark:text-white">
                  CSV Spreadsheet (.csv)
                </div>
                <div className="text-[11px] text-gray-500 dark:text-slate-400">
                  Lightweight comma-separated values compatible with any tool.
                </div>
              </div>
            </div>
            <span className="text-xs font-bold text-indigo-600 dark:text-indigo-400 shrink-0">
              {busyFormat === "csv" ? "Exporting..." : "Download"}
            </span>
          </button>
        </div>

        <div className="flex justify-end pt-1">
          <button
            type="button"
            onClick={onClose}
            className="px-4 py-2 rounded-xl text-xs font-bold bg-gray-100 dark:bg-slate-800 hover:bg-gray-200 dark:hover:bg-slate-700 text-gray-700 dark:text-slate-200 cursor-pointer"
          >
            Cancel
          </button>
        </div>
      </div>
    </div>
  );
}
