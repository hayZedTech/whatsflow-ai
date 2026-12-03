"use client";

import React from "react";

export interface MobileCardBadge {
  label: string;
  variant?: "green" | "emerald" | "amber" | "yellow" | "red" | "blue" | "purple" | "gray";
}

export interface MobileCardRow {
  label: string;
  value: React.ReactNode;
  highlight?: boolean;
  className?: string;
}

export interface MobileCardAction {
  label?: string;
  icon?: React.ReactNode;
  onClick: () => void;
  variant?: "primary" | "secondary" | "warning" | "danger";
  title?: string;
}

interface ResponsiveMobileCardProps {
  avatar?: React.ReactNode;
  title: React.ReactNode;
  onTitleClick?: () => void;
  subtitle?: React.ReactNode;
  badge?: MobileCardBadge | React.ReactNode;
  rows?: MobileCardRow[];
  onView?: () => void;
  onDelete?: () => void;
  extraActions?: (MobileCardAction | React.ReactNode)[];
  viewTitle?: string;
  deleteTitle?: string;
  className?: string;
}

export default function ResponsiveMobileCard({
  avatar,
  title,
  onTitleClick,
  subtitle,
  badge,
  rows = [],
  onView,
  onDelete,
  extraActions = [],
  viewTitle = "View Details",
  deleteTitle = "Delete",
  className = "",
}: ResponsiveMobileCardProps) {
  const renderBadge = () => {
    if (!badge) return null;
    if (React.isValidElement(badge) || typeof badge === "string" || typeof badge === "number") {
      return <div className="shrink-0">{badge}</div>;
    }
    const b = badge as MobileCardBadge;
    if (!b.label) return null;

    const variant = (b.variant || "gray").toLowerCase();
    let badgeClass = "bg-gray-100 text-gray-700 border-gray-200";
    if (variant.includes("green") || variant.includes("emerald")) {
      badgeClass = "bg-emerald-50 text-emerald-700 border-emerald-200/80";
    } else if (variant.includes("amber") || variant.includes("yellow")) {
      badgeClass = "bg-amber-50 text-amber-700 border-amber-200/80";
    } else if (variant.includes("red")) {
      badgeClass = "bg-red-50 text-red-700 border-red-200/80";
    } else if (variant.includes("blue")) {
      badgeClass = "bg-sky-50 text-sky-700 border-sky-200/80";
    } else if (variant.includes("purple")) {
      badgeClass = "bg-purple-50 text-purple-700 border-purple-200/80";
    }

    return (
      <div className="shrink-0">
        <span
          className={`inline-flex items-center px-2.5 py-0.5 rounded-full text-[11px] font-semibold border capitalize ${badgeClass}`}
        >
          {b.label}
        </span>
      </div>
    );
  };

  return (
    <div
      className={`bg-white rounded-2xl border border-gray-200 shadow-xs hover:shadow-sm transition-all p-3.5 sm:p-4 space-y-2.5 ${className}`}
    >
      {/* Tier 1: Header Row */}
      <div className="flex items-start justify-between gap-2.5">
        <div className="flex items-start gap-2.5 min-w-0 flex-1">
          {avatar && (
            <div className="w-10 h-10 rounded-xl overflow-hidden shrink-0 mt-0.5 flex items-center justify-center bg-emerald-50 text-emerald-700 border border-emerald-100">
              {avatar}
            </div>
          )}
          <div className="min-w-0 flex-1">
            {onTitleClick ? (
              <button
                type="button"
                onClick={onTitleClick}
                className="block w-full text-left font-bold text-gray-900 hover:text-emerald-600 text-sm truncate leading-tight cursor-pointer"
              >
                {title}
              </button>
            ) : (
              <h4 className="font-bold text-gray-900 text-sm truncate leading-tight">{title}</h4>
            )}
            {subtitle && (
              <p className="text-[11px] text-gray-500 font-mono mt-0.5 truncate">{subtitle}</p>
            )}
          </div>
        </div>
        {renderBadge()}
      </div>

      {/* Tier 2: Key-Value Data Rows */}
      {rows.length > 0 && (
        <div className="py-2 my-1 border-y border-dashed border-gray-200 space-y-1.5 text-xs">
          {rows.map((row, idx) => (
            <div key={idx} className="flex items-start justify-between gap-3">
              <span className="text-gray-500 shrink-0">{row.label}</span>
              <span
                className={`text-right break-words ${
                  row.className ||
                  (row.highlight ? "font-bold text-emerald-700" : "font-semibold text-gray-900")
                }`}
              >
                {row.value}
              </span>
            </div>
          ))}
        </div>
      )}

      {/* Tier 3: Actions Footer */}
      <div className="flex items-center justify-end gap-1.5 pt-0.5 flex-wrap">
        {extraActions.map((act, idx) => {
          if (!act) return null;
          if (React.isValidElement(act)) {
            return <React.Fragment key={idx}>{act}</React.Fragment>;
          }
          const action = act as MobileCardAction;
          const btnClass =
            action.variant === "primary"
              ? "bg-emerald-50 hover:bg-emerald-100 text-emerald-700 border-emerald-200"
              : action.variant === "warning"
              ? "bg-amber-50 hover:bg-amber-100 text-amber-700 border-amber-200"
              : action.variant === "danger"
              ? "bg-red-50 hover:bg-red-100 text-red-700 border-red-200"
              : "bg-gray-50 hover:bg-gray-100 text-gray-700 border-gray-200";
          return (
            <button
              key={idx}
              type="button"
              onClick={action.onClick}
              title={action.title || action.label}
              className={`inline-flex items-center gap-1.5 px-2.5 py-1.5 text-xs font-semibold rounded-lg border transition-colors cursor-pointer ${btnClass}`}
            >
              {action.icon && <span className="shrink-0">{action.icon}</span>}
              {action.label && <span>{action.label}</span>}
            </button>
          );
        })}

        {onView && (
          <button
            type="button"
            onClick={onView}
            title={viewTitle}
            className="p-1.5 text-sky-600 hover:text-sky-700 hover:bg-sky-50 bg-sky-50/50 rounded-lg transition-colors border border-sky-200/70 cursor-pointer"
          >
            <svg className="w-4 h-4" fill="none" stroke="currentColor" strokeWidth={2} viewBox="0 0 24 24">
              <path strokeLinecap="round" strokeLinejoin="round" d="M15 12a3 3 0 11-6 0 3 3 0 016 0z" />
              <path
                strokeLinecap="round"
                strokeLinejoin="round"
                d="M2.458 12C3.732 7.943 7.523 5 12 5c4.478 0 8.268 2.943 9.542 7-1.274 4.057-5.064 7-9.542 7-4.477 0-8.268-2.943-9.542-7z"
              />
            </svg>
          </button>
        )}

        {onDelete && (
          <button
            type="button"
            onClick={onDelete}
            title={deleteTitle}
            className="p-1.5 text-red-600 hover:text-red-700 hover:bg-red-50 bg-red-50/50 rounded-lg transition-colors border border-red-200/80 cursor-pointer"
          >
            <svg className="w-4 h-4" fill="none" stroke="currentColor" strokeWidth={2} viewBox="0 0 24 24">
              <path
                strokeLinecap="round"
                strokeLinejoin="round"
                d="M19 7l-.867 12.142A2 2 0 0116.138 21H7.862a2 2 0 01-1.995-1.858L5 7m5 4v6m4-6v6m1-10V4a1 1 0 00-1-1h-4a1 1 0 00-1 1v3M4 7h16"
              />
            </svg>
          </button>
        )}
      </div>
    </div>
  );
}
