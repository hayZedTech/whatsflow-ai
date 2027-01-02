"use client";

import React, { useCallback, useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import {
  ViewportDropdownPosition,
  computeViewportDropdownPosition,
  viewportDropdownStyle,
} from "../lib/dropdownPosition";

interface UserProfileMenuProps {
  fullName?: string | null;
  email?: string | null;
  role?: string | null;
  avatarUrl?: string | null;
  isSuperAdmin?: boolean;
  isBusinessOwner?: boolean;
  onOpenAccount: () => void;
  onOpenHelp?: () => void;
  onSwitchToAdmin?: () => void;
  onSwitchToBusiness?: () => void;
  switchToBusinessLabel?: string;
  onSwitchToOwner?: () => void;
  switchToOwnerLabel?: string;
  onSignOut: () => void;
}

function getInitials(fullName?: string | null, email?: string | null): string {
  const cleanName = (fullName || "").trim();
  if (cleanName) {
    const parts = cleanName.split(/\s+/).filter(Boolean);
    if (parts.length >= 2) {
      return `${parts[0][0]}${parts[parts.length - 1][0]}`.toUpperCase();
    }
    return cleanName.slice(0, 2).toUpperCase();
  }
  const cleanEmail = (email || "").trim();
  if (cleanEmail) return cleanEmail.slice(0, 2).toUpperCase();
  return "WF";
}

export default function UserProfileMenu({
  fullName,
  email,
  role,
  avatarUrl,
  isSuperAdmin = false,
  isBusinessOwner = false,
  onOpenAccount,
  onOpenHelp,
  onSwitchToAdmin,
  onSwitchToBusiness,
  switchToBusinessLabel = "Switch to Business Console",
  onSwitchToOwner,
  switchToOwnerLabel = "Switch to Store Dashboard",
  onSignOut,
}: UserProfileMenuProps) {
  const [open, setOpen] = useState(false);
  const [menuPos, setMenuPos] = useState<ViewportDropdownPosition | null>(null);
  const [avatarFailed, setAvatarFailed] = useState(false);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const dropdownRef = useRef<HTMLDivElement>(null);

  const updateMenuPosition = useCallback(() => {
    if (!triggerRef.current) return;
    setMenuPos(
      computeViewportDropdownPosition(triggerRef.current.getBoundingClientRect(), {
        preferredWidth: 256,
        estimatedHeight: 340,
        gap: 8,
      })
    );
  }, []);

  useEffect(() => {
    setAvatarFailed(false);
  }, [avatarUrl]);

  useEffect(() => {
    if (!open) return;
    updateMenuPosition();
    const onDocClick = (e: MouseEvent) => {
      const target = e.target as Node;
      if (triggerRef.current?.contains(target) || dropdownRef.current?.contains(target)) {
        return;
      }
      setOpen(false);
    };
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") setOpen(false);
    };
    const onViewportChange = () => updateMenuPosition();
    document.addEventListener("mousedown", onDocClick);
    document.addEventListener("keydown", onKeyDown);
    window.addEventListener("resize", onViewportChange);
    window.addEventListener("scroll", onViewportChange, true);
    return () => {
      document.removeEventListener("mousedown", onDocClick);
      document.removeEventListener("keydown", onKeyDown);
      window.removeEventListener("resize", onViewportChange);
      window.removeEventListener("scroll", onViewportChange, true);
    };
  }, [open, updateMenuPosition]);

  const initials = getInitials(fullName, email);
  const displayName = (fullName || "").trim() || (email || "").trim() || "Account";
  const roleLabel = (role || (isSuperAdmin ? "super_admin" : "store_owner")).replace(/_/g, " ");

  const menuContent =
    open && menuPos ? (
      <div
        ref={dropdownRef}
        role="menu"
        style={viewportDropdownStyle(menuPos)}
        className="bg-white dark:bg-slate-900 rounded-2xl border border-gray-200 dark:border-slate-700 shadow-2xl z-[90] overflow-y-auto overflow-x-hidden"
      >
          <div className="p-3.5 bg-gradient-to-br from-slate-50 to-emerald-50/60 dark:from-slate-800/80 dark:to-slate-900 border-b border-gray-200 dark:border-slate-800 flex items-center gap-3">
            {avatarUrl && !avatarFailed ? (
              <img
                src={avatarUrl}
                alt={displayName}
                onError={() => setAvatarFailed(true)}
                className="w-11 h-11 rounded-full object-cover border-2 border-white dark:border-slate-700 shadow-xs shrink-0"
              />
            ) : (
              <span className="w-11 h-11 rounded-full bg-gradient-to-br from-emerald-600 to-teal-700 text-white text-sm font-black flex items-center justify-center shadow-xs shrink-0">
                {initials}
              </span>
            )}
            <div className="min-w-0 flex-1">
              <div className="text-xs font-extrabold text-gray-900 dark:text-white truncate">{displayName}</div>
              {email && <div className="text-[11px] text-gray-500 dark:text-slate-400 truncate">{email}</div>}
              <span className="inline-block mt-1 px-2 py-0.5 rounded-full text-[10px] font-bold uppercase bg-indigo-100 text-indigo-800 dark:bg-indigo-500/20 dark:text-indigo-200">
                {roleLabel}
              </span>
            </div>
          </div>

          <div className="p-1.5 space-y-0.5 text-xs font-semibold">
            <button
              type="button"
              onClick={() => {
                setOpen(false);
                onOpenAccount();
              }}
              className="w-full text-left px-3 py-2 rounded-xl hover:bg-gray-100 dark:hover:bg-slate-800 text-gray-800 dark:text-slate-100 cursor-pointer flex items-center justify-between"
            >
              <span>Profile, Photo &amp; Email Alerts</span>
              <span className="text-[10px] text-emerald-600 dark:text-emerald-300 font-bold">Edit</span>
            </button>

            {isSuperAdmin && onSwitchToAdmin && (
              <button
                type="button"
                onClick={() => {
                  setOpen(false);
                  onSwitchToAdmin();
                }}
                className="w-full text-left px-3 py-2 rounded-xl hover:bg-indigo-50 dark:hover:bg-indigo-950/40 text-indigo-700 dark:text-indigo-200 font-bold cursor-pointer"
              >
                Switch to Super Admin Console
              </button>
            )}

            {(isBusinessOwner || isSuperAdmin) && onSwitchToBusiness && (
              <button
                type="button"
                onClick={() => {
                  setOpen(false);
                  onSwitchToBusiness();
                }}
                className="w-full text-left px-3 py-2 rounded-xl hover:bg-sky-50 dark:hover:bg-sky-950/40 text-sky-700 dark:text-sky-200 font-bold cursor-pointer"
              >
                {switchToBusinessLabel}
              </button>
            )}

            {onSwitchToOwner && (
              <button
                type="button"
                onClick={() => {
                  setOpen(false);
                  onSwitchToOwner();
                }}
                className="w-full text-left px-3 py-2 rounded-xl hover:bg-emerald-50 dark:hover:bg-emerald-950/40 text-emerald-700 dark:text-emerald-200 font-bold cursor-pointer"
              >
                {switchToOwnerLabel}
              </button>
            )}

            {onOpenHelp && (
              <button
                type="button"
                onClick={() => {
                  setOpen(false);
                  onOpenHelp();
                }}
                className="w-full text-left px-3 py-2 rounded-xl hover:bg-gray-100 dark:hover:bg-slate-800 text-gray-700 dark:text-slate-200 cursor-pointer"
              >
                Help &amp; Developer Info
              </button>
            )}

            <a
              href="/downloads"
              onClick={() => setOpen(false)}
              className="block w-full text-left px-3 py-2 rounded-xl hover:bg-emerald-50 dark:hover:bg-emerald-950/30 text-emerald-700 dark:text-emerald-300 font-bold"
            >
              Download Apps (APK / iPhone / PC)
            </a>

            <div className="my-1 border-t border-gray-100 dark:border-slate-800" />
            <button
              type="button"
              onClick={() => {
                setOpen(false);
                onSignOut();
              }}
              className="w-full text-left px-3 py-2 rounded-xl hover:bg-rose-50 dark:hover:bg-rose-950/40 text-rose-700 dark:text-rose-300 font-bold cursor-pointer"
            >
              Sign Out
            </button>
          </div>
        </div>
    ) : null;

  return (
    <div className="relative shrink-0">
      <button
        ref={triggerRef}
        type="button"
        onClick={() => {
          if (!open) updateMenuPosition();
          setOpen((prev) => !prev);
        }}
        title={`${displayName}${email ? ` (${email})` : ""}`}
        aria-haspopup="menu"
        aria-expanded={open}
        className="inline-flex items-center gap-1.5 p-1 pr-2 rounded-full bg-gray-100 dark:bg-slate-800 hover:bg-gray-200 dark:hover:bg-slate-700 border border-gray-200 dark:border-slate-700 transition cursor-pointer"
      >
        {avatarUrl && !avatarFailed ? (
          <img
            src={avatarUrl}
            alt={displayName}
            onError={() => setAvatarFailed(true)}
            className="w-7 h-7 sm:w-8 sm:h-8 rounded-full object-cover border border-emerald-500/40"
          />
        ) : (
          <span className="w-7 h-7 sm:w-8 sm:h-8 rounded-full bg-gradient-to-br from-emerald-600 to-teal-700 text-white text-[11px] sm:text-xs font-black flex items-center justify-center shadow-2xs">
            {initials}
          </span>
        )}
        <svg
          className={`w-3.5 h-3.5 text-gray-500 dark:text-slate-300 transition-transform ${open ? "rotate-180" : ""}`}
          fill="none"
          stroke="currentColor"
          strokeWidth={2.2}
          viewBox="0 0 24 24"
        >
          <path strokeLinecap="round" strokeLinejoin="round" d="M19 9l-7 7-7-7" />
        </svg>
      </button>

      {menuContent && (typeof document !== "undefined" ? createPortal(menuContent, document.body) : menuContent)}
    </div>
  );
}
