"use client";

import React, { useEffect } from "react";

export type AlertVariant = "success" | "error" | "warning" | "info";

export interface ToastItem {
  id: string;
  variant: AlertVariant;
  title: string;
  message?: string;
}

export interface ConfirmDialogOptions {
  title: string;
  message: string;
  confirmLabel?: string;
  cancelLabel?: string;
  variant?: "danger" | "warning" | "emerald";
  onConfirm: () => void | Promise<void>;
}

export interface PopupAlertOptions {
  variant?: AlertVariant;
  title: string;
  message: string;
  confirmLabel?: string;
  actionLabel?: string;
  onAction?: () => void | Promise<void>;
}

const POPUP_EVENT = "whatsflow:popup-alert";
const TOAST_EVENT = "whatsflow:toast-alert";

export function emitPopupAlert(options: PopupAlertOptions) {
  if (typeof window === "undefined") return;
  window.dispatchEvent(new CustomEvent<PopupAlertOptions>(POPUP_EVENT, { detail: options }));
}

export function emitToastAlert(options: Omit<ToastItem, "id">) {
  if (typeof window === "undefined") return;
  window.dispatchEvent(new CustomEvent<Omit<ToastItem, "id">>(TOAST_EVENT, { detail: options }));
}

export function PopupAlertModal({
  alert,
  onClose,
}: {
  alert: PopupAlertOptions | null;
  onClose: () => void;
}) {
  const [actionBusy, setActionBusy] = React.useState(false);

  useEffect(() => {
    if (!alert) return;
    function onKey(e: KeyboardEvent) {
      if (e.key === "Escape" && !actionBusy) onClose();
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [alert, actionBusy, onClose]);

  if (!alert) return null;

  const variant = alert.variant || "error";
  const iconWrap =
    variant === "error"
      ? "bg-rose-100 dark:bg-rose-500/20 text-rose-600 dark:text-rose-300 ring-8 ring-rose-50 dark:ring-rose-500/10"
      : variant === "warning"
      ? "bg-amber-100 dark:bg-amber-500/20 text-amber-600 dark:text-amber-300 ring-8 ring-amber-50 dark:ring-amber-500/10"
      : variant === "success"
      ? "bg-emerald-100 dark:bg-emerald-500/20 text-emerald-600 dark:text-emerald-300 ring-8 ring-emerald-50 dark:ring-emerald-500/10"
      : "bg-sky-100 dark:bg-sky-500/20 text-sky-600 dark:text-sky-300 ring-8 ring-sky-50 dark:ring-sky-500/10";

  const okBtn =
    variant === "error"
      ? "bg-rose-600 hover:bg-rose-700 text-white"
      : variant === "warning"
      ? "bg-amber-600 hover:bg-amber-700 text-white"
      : variant === "success"
      ? "bg-emerald-600 hover:bg-emerald-700 text-white"
      : "bg-sky-600 hover:bg-sky-700 text-white";

  return (
    <div
      className="fixed inset-0 z-[150] bg-slate-950/65 backdrop-blur-xs flex items-center justify-center p-4"
      onClick={() => {
        if (!actionBusy) (onClose as () => void)();
      }}
    >
      <div
        role="alertdialog"
        aria-modal="true"
        className="bg-white dark:bg-slate-900 rounded-3xl border border-slate-200 dark:border-slate-700/80 shadow-2xl w-full max-w-sm max-h-[90vh] overflow-y-auto p-6 text-center space-y-4 animate-modal-pop"
        onClick={(e) => e.stopPropagation()}
      >
        <div className={`w-14 h-14 mx-auto rounded-full flex items-center justify-center ${iconWrap}`}>
          {variant === "error" ? (
            <svg className="w-7 h-7" fill="none" stroke="currentColor" strokeWidth={2.4} viewBox="0 0 24 24">
              <path strokeLinecap="round" strokeLinejoin="round" d="M6 18L18 6M6 6l12 12" />
            </svg>
          ) : variant === "success" ? (
            <svg className="w-7 h-7" fill="none" stroke="currentColor" strokeWidth={2.4} viewBox="0 0 24 24">
              <path strokeLinecap="round" strokeLinejoin="round" d="M4.5 12.75l6 6 9-13.5" />
            </svg>
          ) : (
            <svg className="w-7 h-7" fill="none" stroke="currentColor" strokeWidth={2.2} viewBox="0 0 24 24">
              <path
                strokeLinecap="round"
                strokeLinejoin="round"
                d="M12 9v3.75m-9.303 3.376c-.866 1.5.217 3.374 1.948 3.374h14.71c1.73 0 2.813-1.874 1.948-3.374L13.949 3.378c-.866-1.5-3.032-1.5-3.898 0L2.697 16.126zM12 15.75h.007v.008H12v-.008z"
              />
            </svg>
          )}
        </div>
        <div className="space-y-1.5">
          <h3 className="text-lg font-black text-slate-900 dark:text-white tracking-tight">{alert.title}</h3>
          <p className="text-xs sm:text-sm text-slate-600 dark:text-slate-200 leading-relaxed break-words">
            {alert.message}
          </p>
        </div>
        <div className="flex flex-col sm:flex-row items-center justify-center gap-2 pt-1">
          {alert.actionLabel && alert.onAction && (
            <button
              type="button"
              disabled={actionBusy}
              onClick={async () => {
                setActionBusy(true);
                const closingAlert = alert;
                try {
                  await alert.onAction?.();
                  (onClose as (ref?: PopupAlertOptions) => void)(closingAlert);
                } finally {
                  setActionBusy(false);
                }
              }}
              className="w-full sm:w-auto flex-1 py-2.5 px-4 rounded-xl text-xs font-bold bg-slate-100 dark:bg-slate-800 hover:bg-slate-200 dark:hover:bg-slate-700 text-slate-800 dark:text-white cursor-pointer disabled:opacity-50"
            >
              {actionBusy ? "Working..." : alert.actionLabel}
            </button>
          )}
          <button
            type="button"
            disabled={actionBusy}
            onClick={() => (onClose as () => void)()}
            className={`w-full sm:w-auto flex-1 py-2.5 px-5 rounded-xl text-xs sm:text-sm font-extrabold shadow-sm transition cursor-pointer disabled:opacity-50 ${okBtn}`}
          >
            {alert.confirmLabel || "OK"}
          </button>
        </div>
      </div>
    </div>
  );
}

export function GlobalAlertHost() {
  const [toasts, setToasts] = React.useState<ToastItem[]>([]);
  const [popup, setPopup] = React.useState<PopupAlertOptions | null>(null);
  const timersRef = React.useRef<number[]>([]);

  useEffect(() => {
    function onToast(ev: Event) {
      const detail = (ev as CustomEvent<Omit<ToastItem, "id">>).detail;
      if (!detail) return;
      const id = `${Date.now()}-${Math.random().toString(36).slice(2, 7)}`;
      setToasts((prev) => [...prev.slice(-3), { ...detail, id }]);
      const timerId = window.setTimeout(() => {
        setToasts((prev) => prev.filter((t) => t.id !== id));
        timersRef.current = timersRef.current.filter((x) => x !== timerId);
      }, 4500);
      timersRef.current.push(timerId);
    }
    function onPopup(ev: Event) {
      const detail = (ev as CustomEvent<PopupAlertOptions>).detail;
      if (!detail) return;
      setPopup(detail);
    }
    window.addEventListener(TOAST_EVENT, onToast);
    window.addEventListener(POPUP_EVENT, onPopup);
    return () => {
      window.removeEventListener(TOAST_EVENT, onToast);
      window.removeEventListener(POPUP_EVENT, onPopup);
      for (const tid of timersRef.current) window.clearTimeout(tid);
      timersRef.current = [];
    };
  }, []);

  return (
    <>
      <ToastStack toasts={toasts} onDismiss={(id) => setToasts((prev) => prev.filter((t) => t.id !== id))} />
      <PopupAlertModal
        alert={popup}
        onClose={(ref?: PopupAlertOptions) =>
          setPopup((prev) => (!ref || prev === ref ? null : prev))
        }
      />
    </>
  );
}

export function ToastStack({
  toasts,
  onDismiss,
}: {
  toasts: ToastItem[];
  onDismiss: (id: string) => void;
}) {
  if (toasts.length === 0) return null;

  return (
    <div className="fixed top-4 right-4 z-[140] flex flex-col gap-2.5 w-[calc(100vw-2rem)] max-w-sm pointer-events-none">
      {toasts.map((t) => {
        const styles =
          t.variant === "success"
            ? {
                ring: "border-emerald-200 dark:border-emerald-500/40 bg-white/95 dark:bg-slate-900/95",
                iconBg: "bg-emerald-100 dark:bg-emerald-500/20 text-emerald-600 dark:text-emerald-300",
                bar: "bg-emerald-500",
              }
            : t.variant === "error"
            ? {
                ring: "border-rose-200 dark:border-rose-500/40 bg-white/95 dark:bg-slate-900/95",
                iconBg: "bg-rose-100 dark:bg-rose-500/20 text-rose-600 dark:text-rose-300",
                bar: "bg-rose-500",
              }
            : t.variant === "warning"
            ? {
                ring: "border-amber-200 dark:border-amber-500/40 bg-white/95 dark:bg-slate-900/95",
                iconBg: "bg-amber-100 dark:bg-amber-500/20 text-amber-600 dark:text-amber-300",
                bar: "bg-amber-500",
              }
            : {
                ring: "border-sky-200 dark:border-sky-500/40 bg-white/95 dark:bg-slate-900/95",
                iconBg: "bg-sky-100 dark:bg-sky-500/20 text-sky-600 dark:text-sky-300",
                bar: "bg-sky-500",
              };

        return (
          <div
            key={t.id}
            role="status"
            className={`pointer-events-auto relative overflow-hidden rounded-2xl border shadow-xl backdrop-blur-md p-3.5 pr-9 animate-toast-in ${styles.ring}`}
          >
            <div className={`absolute left-0 top-0 bottom-0 w-1 ${styles.bar}`} />
            <div className="flex items-start gap-3 pl-1.5">
              <div className={`w-8 h-8 rounded-xl shrink-0 flex items-center justify-center ${styles.iconBg}`}>
                {t.variant === "success" && (
                  <svg className="w-4 h-4" fill="none" stroke="currentColor" strokeWidth={2.5} viewBox="0 0 24 24">
                    <path strokeLinecap="round" strokeLinejoin="round" d="M4.5 12.75l6 6 9-13.5" />
                  </svg>
                )}
                {t.variant === "error" && (
                  <svg className="w-4 h-4" fill="none" stroke="currentColor" strokeWidth={2.4} viewBox="0 0 24 24">
                    <path strokeLinecap="round" strokeLinejoin="round" d="M6 18L18 6M6 6l12 12" />
                  </svg>
                )}
                {t.variant === "warning" && (
                  <svg className="w-4 h-4" fill="none" stroke="currentColor" strokeWidth={2.3} viewBox="0 0 24 24">
                    <path
                      strokeLinecap="round"
                      strokeLinejoin="round"
                      d="M12 9v3.75m9-.75a9 9 0 11-18 0 9 9 0 0118 0zm-9 3.75h.008v.008H12v-.008z"
                    />
                  </svg>
                )}
                {t.variant === "info" && (
                  <svg className="w-4 h-4" fill="none" stroke="currentColor" strokeWidth={2.3} viewBox="0 0 24 24">
                    <path
                      strokeLinecap="round"
                      strokeLinejoin="round"
                      d="M11.25 11.25l.041-.02a.75.75 0 011.063.852l-.708 2.836a.75.75 0 001.063.853l.041-.021M21 12a9 9 0 11-18 0 9 9 0 0118 0zm-9-3.75h.008v.008H12V8.25z"
                    />
                  </svg>
                )}
              </div>
              <div className="min-w-0 flex-1">
                <div className="text-xs font-extrabold text-slate-900 dark:text-white leading-snug">{t.title}</div>
                {t.message && (
                  <div className="text-[11px] text-slate-600 dark:text-slate-200 mt-0.5 leading-snug break-words">
                    {t.message}
                  </div>
                )}
              </div>
            </div>
            <button
              type="button"
              onClick={() => onDismiss(t.id)}
              aria-label="Close notification"
              className="absolute top-2.5 right-2.5 p-1 rounded-lg text-slate-400 hover:text-slate-700 dark:text-slate-300 dark:hover:text-white hover:bg-slate-100 dark:hover:bg-slate-800 transition cursor-pointer"
            >
              <svg className="w-3.5 h-3.5" fill="none" stroke="currentColor" strokeWidth={2.3} viewBox="0 0 24 24">
                <path strokeLinecap="round" strokeLinejoin="round" d="M6 18L18 6M6 6l12 12" />
              </svg>
            </button>
          </div>
        );
      })}
    </div>
  );
}

export function ConfirmAlertModal({
  dialog,
  busy,
  onClose,
  onConfirm,
}: {
  dialog: ConfirmDialogOptions | null;
  busy: boolean;
  onClose: () => void;
  onConfirm: () => void;
}) {
  useEffect(() => {
    if (!dialog) return;
    function onKey(e: KeyboardEvent) {
      if (e.key === "Escape" && !busy) onClose();
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [dialog, busy, onClose]);

  if (!dialog) return null;

  const variant = dialog.variant || "danger";
  const iconWrap =
    variant === "danger"
      ? "bg-rose-100 dark:bg-rose-500/20 text-rose-600 dark:text-rose-300 ring-8 ring-rose-50 dark:ring-rose-500/10"
      : variant === "warning"
      ? "bg-amber-100 dark:bg-amber-500/20 text-amber-600 dark:text-amber-300 ring-8 ring-amber-50 dark:ring-amber-500/10"
      : "bg-emerald-100 dark:bg-emerald-500/20 text-emerald-600 dark:text-emerald-300 ring-8 ring-emerald-50 dark:ring-emerald-500/10";

  const confirmBtn =
    variant === "danger"
      ? "bg-rose-600 hover:bg-rose-700 text-white shadow-rose-500/20"
      : variant === "warning"
      ? "bg-amber-600 hover:bg-amber-700 text-white shadow-amber-500/20"
      : "bg-emerald-600 hover:bg-emerald-700 text-white shadow-emerald-500/20";

  return (
    <div
      className="fixed inset-0 z-[80] bg-slate-950/70 backdrop-blur-xs flex items-center justify-center p-4"
      onClick={() => {
        if (!busy) onClose();
      }}
    >
      <div
        role="alertdialog"
        aria-modal="true"
        className="bg-white dark:bg-slate-900 rounded-3xl border border-slate-200 dark:border-slate-700/80 shadow-2xl w-full max-w-sm max-h-[90vh] overflow-y-auto p-6 text-center space-y-4 animate-modal-pop"
        onClick={(e) => e.stopPropagation()}
      >
        <div className={`w-14 h-14 mx-auto rounded-full flex items-center justify-center ${iconWrap}`}>
          {variant === "danger" ? (
            <svg className="w-7 h-7" fill="none" stroke="currentColor" strokeWidth={2} viewBox="0 0 24 24">
              <path
                strokeLinecap="round"
                strokeLinejoin="round"
                d="M14.74 9l-.346 9m-4.788 0L9.26 9m9.968-3.21c.342.052.682.107 1.022.166m-1.022-.165L18.16 19.673a2.25 2.25 0 01-2.244 2.077H8.084a2.25 2.25 0 01-2.244-2.077L4.772 5.79m14.456 0a48.108 48.108 0 00-3.478-.397m-12 .562c.34-.059.68-.114 1.022-.165m0 0a48.11 48.11 0 013.478-.397m7.5 0v-.916c0-1.18-.91-2.164-2.09-2.201a51.964 51.964 0 00-3.32 0c-1.18.037-2.09 1.022-2.09 2.201v.916m7.5 0a48.667 48.667 0 00-7.5 0"
              />
            </svg>
          ) : variant === "emerald" ? (
            <svg className="w-7 h-7" fill="none" stroke="currentColor" strokeWidth={2.2} viewBox="0 0 24 24">
              <path strokeLinecap="round" strokeLinejoin="round" d="M4.5 12.75l6 6 9-13.5" />
            </svg>
          ) : (
            <svg className="w-7 h-7" fill="none" stroke="currentColor" strokeWidth={2.1} viewBox="0 0 24 24">
              <path
                strokeLinecap="round"
                strokeLinejoin="round"
                d="M12 9v3.75m-9.303 3.376c-.866 1.5.217 3.374 1.948 3.374h14.71c1.73 0 2.813-1.874 1.948-3.374L13.949 3.378c-.866-1.5-3.032-1.5-3.898 0L2.697 16.126zM12 15.75h.007v.008H12v-.008z"
              />
            </svg>
          )}
        </div>

        <div className="space-y-1.5">
          <h3 className="text-lg font-black text-slate-900 dark:text-white tracking-tight">{dialog.title}</h3>
          <p className="text-xs sm:text-sm text-slate-600 dark:text-slate-200 leading-relaxed">{dialog.message}</p>
        </div>

        <div className="flex items-center justify-center gap-2.5 pt-2">
          <button
            type="button"
            disabled={busy}
            onClick={onClose}
            className="flex-1 py-2.5 px-4 rounded-xl text-xs sm:text-sm font-bold bg-slate-100 dark:bg-slate-800 hover:bg-slate-200 dark:hover:bg-slate-700 text-slate-800 dark:text-white transition cursor-pointer disabled:opacity-50"
          >
            {dialog.cancelLabel || "Cancel"}
          </button>
          <button
            type="button"
            disabled={busy}
            onClick={onConfirm}
            className={`flex-1 py-2.5 px-4 rounded-xl text-xs sm:text-sm font-extrabold shadow-sm transition cursor-pointer disabled:opacity-50 ${confirmBtn}`}
          >
            {busy ? "Working..." : dialog.confirmLabel || "Confirm"}
          </button>
        </div>
      </div>
    </div>
  );
}
