"use client";

import React from "react";

export function Spinner({
  size = "sm",
  className = "",
}: {
  size?: "xs" | "sm" | "md" | "lg";
  className?: string;
}) {
  const dims =
    size === "xs"
      ? "w-3 h-3 border-[2px]"
      : size === "sm"
      ? "w-4 h-4 border-[2px]"
      : size === "md"
      ? "w-6 h-6 border-[2.5px]"
      : "w-9 h-9 border-[3px]";

  return (
    <span
      role="status"
      aria-label="Loading"
      className={`inline-block rounded-full border-current border-t-transparent animate-spin shrink-0 ${dims} ${className}`}
    />
  );
}

export function ButtonLoader({
  busy,
  busyText,
  idleText,
}: {
  busy: boolean;
  busyText: string;
  idleText: string;
}) {
  return (
    <span className="inline-flex items-center justify-center gap-1.5">
      {busy && <Spinner size="xs" />}
      <span>{busy ? busyText : idleText}</span>
    </span>
  );
}

export function SectionSyncBadge({
  busy,
  label = "Syncing...",
}: {
  busy: boolean;
  label?: string;
}) {
  if (!busy) return null;
  return (
    <span className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-[11px] font-bold bg-indigo-50 text-indigo-700 border border-indigo-200 dark:bg-indigo-950/60 dark:text-indigo-200 dark:border-indigo-500/40">
      <Spinner size="xs" className="text-indigo-600 dark:text-indigo-300" />
      <span>{label}</span>
    </span>
  );
}

export function TableSectionSkeleton({
  rows = 4,
  cols = 5,
  label = "Loading records...",
}: {
  rows?: number;
  cols?: number;
  label?: string;
}) {
  return (
    <div className="bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-800 overflow-hidden shadow-2xs">
      <div className="px-4 py-3 bg-gray-50/80 dark:bg-slate-800/50 border-b border-gray-100 dark:border-slate-800 flex items-center justify-between">
        <span className="inline-flex items-center gap-2 text-xs font-bold text-gray-600 dark:text-slate-300">
          <Spinner size="xs" className="text-emerald-600 dark:text-emerald-400" />
          <span>{label}</span>
        </span>
        <div className="h-3 w-20 rounded-full wf-shimmer" />
      </div>
      <div className="divide-y divide-gray-100 dark:divide-slate-800 p-4 space-y-3">
        {Array.from({ length: rows }).map((_, rIdx) => (
          <div key={rIdx} className="grid gap-3 pt-2 first:pt-0" style={{ gridTemplateColumns: `repeat(${cols}, minmax(0, 1fr))` }}>
            {Array.from({ length: cols }).map((__, cIdx) => (
              <div
                key={cIdx}
                className={`h-4 rounded-lg wf-shimmer ${cIdx === 0 ? "w-4/5" : "w-3/4"}`}
              />
            ))}
          </div>
        ))}
      </div>
    </div>
  );
}

export function CardGridSkeleton({
  count = 2,
  label = "Loading items...",
}: {
  count?: number;
  label?: string;
}) {
  return (
    <div className="space-y-3">
      <div className="inline-flex items-center gap-2 text-xs font-bold text-gray-600 dark:text-slate-300 px-1">
        <Spinner size="xs" className="text-indigo-600 dark:text-indigo-400" />
        <span>{label}</span>
      </div>
      <div className="grid sm:grid-cols-2 gap-3">
        {Array.from({ length: count }).map((_, i) => (
          <div
            key={i}
            className="bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-800 p-4 space-y-3"
          >
            <div className="flex items-center justify-between gap-2">
              <div className="h-4 w-36 rounded-lg wf-shimmer" />
              <div className="h-5 w-16 rounded-full wf-shimmer" />
            </div>
            <div className="h-3 w-48 rounded-lg wf-shimmer" />
            <div className="flex gap-2 pt-1">
              <div className="h-7 w-20 rounded-lg wf-shimmer" />
              <div className="h-7 w-20 rounded-lg wf-shimmer" />
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}

export function FormSkeleton({
  lines = 3,
  label = "Loading details...",
}: {
  lines?: number;
  label?: string;
}) {
  return (
    <div className="space-y-3 py-2">
      <div className="inline-flex items-center gap-2 text-xs font-bold text-gray-600 dark:text-slate-300">
        <Spinner size="xs" className="text-emerald-600 dark:text-emerald-400" />
        <span>{label}</span>
      </div>
      {Array.from({ length: lines }).map((_, idx) => (
        <div key={idx} className="space-y-1.5">
          <div className="h-3 w-24 rounded wf-shimmer" />
          <div className="h-9 w-full rounded-xl wf-shimmer" />
        </div>
      ))}
    </div>
  );
}
