"use client";

import { useRef, useState } from "react";
import { emitPopupAlert } from "./AlertSystem";

function matchesAccept(file: File, accept?: string): boolean {
  const clean = (accept || "").trim();
  if (!clean) return true;
  const tokens = clean.split(",").map((t) => t.trim().toLowerCase()).filter(Boolean);
  if (tokens.length === 0) return true;
  const nameLower = (file.name || "").toLowerCase();
  const typeLower = (file.type || "").toLowerCase();
  return tokens.some((tok) => {
    if (tok.startsWith(".")) return nameLower.endsWith(tok);
    if (tok.endsWith("/*")) return typeLower.startsWith(tok.slice(0, -1));
    return typeLower === tok;
  });
}

interface FileUploadDropzoneProps {
  accept?: string;
  file: File | null;
  onFileSelect: (file: File | null) => void;
  title?: string;
  subtitle?: string;
  badgeText?: string;
  kind?: "pdf" | "image" | "audio" | "file";
  disabled?: boolean;
  compact?: boolean;
  className?: string;
}

function formatFileSize(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) return "0 KB";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

export default function FileUploadDropzone({
  accept,
  file,
  onFileSelect,
  title = "Click to choose a file or drag & drop here",
  subtitle = "Select a file from your device to upload",
  badgeText,
  kind = "file",
  disabled = false,
  compact = false,
  className = "",
}: FileUploadDropzoneProps) {
  const inputRef = useRef<HTMLInputElement | null>(null);
  const [dragging, setDragging] = useState(false);

  const openPicker = () => {
    if (disabled) return;
    inputRef.current?.click();
  };

  const acceptLabel =
    badgeText ||
    (kind === "pdf"
      ? "PDF Document"
      : kind === "audio"
      ? "WAV / MP3 Audio"
      : kind === "image"
      ? "PNG / JPG / WEBP"
      : "Supported File");

  return (
    <div className={className}>
      <input
        ref={inputRef}
        type="file"
        accept={accept}
        disabled={disabled}
        onChange={(e) => {
          const picked = e.target.files?.[0] || null;
          e.target.value = "";
          if (!picked) return;
          if (!matchesAccept(picked, accept)) {
            emitPopupAlert({
              variant: "error",
              title: "Unsupported File Type",
              message: `"${picked.name}" does not match the accepted format (${acceptLabel}).`,
            });
            return;
          }
          onFileSelect(picked);
        }}
        className="hidden"
      />

      {!file ? (
        <button
          type="button"
          disabled={disabled}
          onClick={openPicker}
          onDragOver={(e) => {
            if (disabled) return;
            e.preventDefault();
            setDragging(true);
          }}
          onDragLeave={(e) => {
            if (!e.currentTarget.contains(e.relatedTarget as Node)) {
              setDragging(false);
            }
          }}
          onDrop={(e) => {
            e.preventDefault();
            setDragging(false);
            if (disabled) return;
            const dropped = e.dataTransfer?.files?.[0] || null;
            if (!dropped) return;
            if (!matchesAccept(dropped, accept)) {
              emitPopupAlert({
                variant: "error",
                title: "Unsupported File Type",
                message: `"${dropped.name}" does not match the accepted format (${acceptLabel}).`,
              });
              return;
            }
            onFileSelect(dropped);
          }}
          className={`w-full text-left rounded-2xl border-2 border-dashed transition-all cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed flex flex-wrap sm:flex-nowrap items-center gap-3 ${
            compact ? "px-3.5 py-2.5" : "px-4 py-4"
          } ${
            dragging
              ? "border-sky-500 bg-sky-50/90 dark:bg-sky-950/40 ring-2 ring-sky-400/40"
              : "border-slate-300 dark:border-slate-600 bg-slate-50/80 dark:bg-slate-800/50 hover:border-sky-500 hover:bg-sky-50/40 dark:hover:bg-slate-800"
          }`}
        >
          <span
            className={`shrink-0 rounded-xl flex items-center justify-center border ${
              compact ? "w-9 h-9" : "w-11 h-11"
            } bg-sky-100 dark:bg-sky-950/60 border-sky-200 dark:border-sky-500/40 text-sky-700 dark:text-sky-300`}
          >
            {kind === "audio" ? (
              <svg className="w-5 h-5" fill="none" stroke="currentColor" strokeWidth={2} viewBox="0 0 24 24">
                <path strokeLinecap="round" strokeLinejoin="round" d="M12 18.75a6 6 0 006-6v-1.5m-6 7.5a6 6 0 01-6-6v-1.5m6 7.5v3.75m-3.75 0h7.5M12 15.75a3 3 0 01-3-3V4.5a3 3 0 116 0v8.25a3 3 0 01-3 3z" />
              </svg>
            ) : kind === "image" ? (
              <svg className="w-5 h-5" fill="none" stroke="currentColor" strokeWidth={2} viewBox="0 0 24 24">
                <path strokeLinecap="round" strokeLinejoin="round" d="M2.25 15.75l5.159-5.159a2.25 2.25 0 013.182 0l5.159 5.159m-1.5-1.5l1.409-1.409a2.25 2.25 0 013.182 0l2.909 2.909m-18 3.75h16.5a1.5 1.5 0 001.5-1.5V6a1.5 1.5 0 00-1.5-1.5H3.75A1.5 1.5 0 002.25 6v12a1.5 1.5 0 001.5 1.5zm10.5-11.25h.008v.008h-.008V8.25zm.375 0a.375.375 0 11-.75 0 .375.375 0 01.75 0z" />
              </svg>
            ) : (
              <svg className="w-5 h-5" fill="none" stroke="currentColor" strokeWidth={2} viewBox="0 0 24 24">
                <path strokeLinecap="round" strokeLinejoin="round" d="M12 16.5V9.75m0 0l3 3m-3-3l-3 3M6.75 19.5a4.5 4.5 0 01-1.41-8.775 5.25 5.25 0 0110.233-2.33 3 3 0 013.758 3.848A3.752 3.752 0 0118 19.5H6.75z" />
              </svg>
            )}
          </span>
          <span className="min-w-0 flex-1">
            <span className="block text-xs font-extrabold text-slate-900 dark:text-white">
              {title}
            </span>
            <span className="block text-[11px] text-slate-500 dark:text-slate-300 mt-0.5 truncate">
              {subtitle}
            </span>
          </span>
          <span className="shrink-0 inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-white dark:bg-slate-900 border border-slate-300 dark:border-slate-600 text-[11px] font-extrabold text-slate-800 dark:text-slate-100 shadow-2xs">
            Choose File
          </span>
        </button>
      ) : (
        <div
          className={`w-full rounded-2xl border border-emerald-300 dark:border-emerald-500/40 bg-emerald-50/70 dark:bg-emerald-950/30 flex flex-wrap items-center justify-between gap-2.5 ${
            compact ? "px-3 py-2" : "px-3.5 py-3"
          }`}
        >
          <div className="flex items-center gap-2.5 min-w-0 flex-1">
            <span className="w-9 h-9 rounded-xl bg-emerald-600 text-white flex items-center justify-center shrink-0 shadow-2xs">
              <svg className="w-4 h-4" fill="none" stroke="currentColor" strokeWidth={2.2} viewBox="0 0 24 24">
                <path strokeLinecap="round" strokeLinejoin="round" d="M19.5 14.25v-2.625a3.375 3.375 0 00-3.375-3.375h-1.5A1.125 1.125 0 0113.5 7.125v-1.5a3.375 3.375 0 00-3.375-3.375H8.25m2.25 0H5.625c-.621 0-1.125.504-1.125 1.125v17.25c0 .621.504 1.125 1.125 1.125h12.75c.621 0 1.125-.504 1.125-1.125V11.25a9 9 0 00-9-9z" />
              </svg>
            </span>
            <div className="min-w-0">
              <div className="text-xs font-extrabold text-emerald-950 dark:text-emerald-100 truncate">
                {file.name}
              </div>
              <div className="text-[11px] font-semibold text-emerald-800/80 dark:text-emerald-200/80 flex items-center gap-1.5">
                <span>{acceptLabel}</span>
                <span>&bull;</span>
                <span>{formatFileSize(file.size)}</span>
              </div>
            </div>
          </div>
          <div className="flex items-center gap-1.5 shrink-0">
            <button
              type="button"
              disabled={disabled}
              onClick={openPicker}
              className="px-2.5 py-1.5 rounded-xl bg-white dark:bg-slate-900 border border-emerald-300 dark:border-emerald-500/40 text-emerald-800 dark:text-emerald-200 text-[11px] font-bold hover:bg-emerald-50 cursor-pointer disabled:opacity-50"
            >
              Change
            </button>
            <button
              type="button"
              disabled={disabled}
              onClick={() => onFileSelect(null)}
              aria-label="Clear selected file"
              className="px-2.5 py-1.5 rounded-xl bg-rose-50 dark:bg-rose-950/50 border border-rose-200 dark:border-rose-500/40 text-rose-700 dark:text-rose-200 text-[11px] font-bold hover:bg-rose-100 cursor-pointer disabled:opacity-50"
            >
              Remove
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
