"use client";

import React, { useEffect, useRef, useState } from "react";

export const COUNTRY_DIAL_CODES = [
  { code: "+234", label: "NG +234" },
  { code: "+233", label: "GH +233" },
  { code: "+254", label: "KE +254" },
  { code: "+27", label: "ZA +27" },
  { code: "+44", label: "UK +44" },
  { code: "+1", label: "US +1" },
  { code: "+971", label: "AE +971" },
  { code: "+91", label: "IN +91" },
  { code: "+49", label: "DE +49" },
  { code: "+33", label: "FR +33" },
  { code: "", label: "Other (+)" },
];

export function formatPhoneWithDialCode(rawInput: string, dialCode: string): string {
  const cleaned = rawInput.trim().replace(/[\s-]/g, "");
  if (!cleaned) return "";
  if (cleaned.startsWith("+")) return cleaned;
  if (dialCode) {
    return `${dialCode}${cleaned.replace(/^0+/, "")}`;
  }
  return `+${cleaned}`;
}

export function splitPhoneAndDialCode(fullPhone: string): { dialCode: string; local: string } {
  const raw = (fullPhone || "").trim().replace(/[\s-]/g, "");
  if (!raw) return { dialCode: "+234", local: "" };
  const matched = COUNTRY_DIAL_CODES.filter((c) => c.code)
    .sort((a, b) => b.code.length - a.code.length)
    .find((c) => raw.startsWith(c.code));
  if (matched) {
    return { dialCode: matched.code, local: raw.slice(matched.code.length) };
  }
  return { dialCode: "", local: raw };
}

interface PhoneInputProps {
  value: string;
  onChange: (fullPhone: string) => void;
  placeholder?: string;
  required?: boolean;
  disabled?: boolean;
  wrapperClassName?: string;
  inputClassName?: string;
  selectClassName?: string;
  ariaLabel?: string;
  title?: string;
}

export default function PhoneInput({
  value,
  onChange,
  placeholder = "8012345678",
  required = false,
  disabled = false,
  wrapperClassName = "",
  inputClassName = "bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 text-gray-900 dark:text-white rounded-xl px-3 py-2 text-xs",
  selectClassName = "bg-gray-50 dark:bg-slate-800 border border-gray-300 dark:border-slate-700 text-gray-900 dark:text-white rounded-xl px-2 py-2 text-xs font-semibold shrink-0",
  ariaLabel = "Country dial code",
  title,
}: PhoneInputProps) {
  const [dialCode, setDialCode] = useState("+234");
  const [localNumber, setLocalNumber] = useState("");
  const lastEmittedRef = useRef<string | null>(null);

  useEffect(() => {
    const trimmed = (value || "").trim();
    if (lastEmittedRef.current !== null && trimmed === lastEmittedRef.current) {
      return;
    }
    lastEmittedRef.current = trimmed;
    if (!trimmed) {
      setLocalNumber("");
      return;
    }
    const parsed = splitPhoneAndDialCode(trimmed);
    setDialCode(parsed.dialCode);
    setLocalNumber(parsed.local);
  }, [value]);

  function emitChange(nextLocal: string, nextCode: string) {
    const formatted = formatPhoneWithDialCode(nextLocal, nextCode);
    lastEmittedRef.current = formatted.trim();
    onChange(formatted);
  }

  return (
    <div className={`flex items-center gap-1.5 min-w-0 ${wrapperClassName}`} title={title}>
      <select
        value={dialCode}
        disabled={disabled}
        aria-label={ariaLabel}
        onChange={(e) => {
          const nextCode = e.target.value;
          setDialCode(nextCode);
          emitChange(localNumber, nextCode);
        }}
        className={`${selectClassName} focus:outline-none focus:ring-2 focus:ring-emerald-500`}
      >
        {COUNTRY_DIAL_CODES.map((c) => (
          <option key={c.label} value={c.code}>
            {c.label}
          </option>
        ))}
      </select>
      <input
        type="tel"
        required={required}
        disabled={disabled}
        value={localNumber}
        onChange={(e) => {
          const nextLocal = e.target.value;
          setLocalNumber(nextLocal);
          emitChange(nextLocal, dialCode);
        }}
        placeholder={dialCode ? placeholder : "+2348012345678"}
        className={`flex-1 min-w-0 w-full ${inputClassName} focus:outline-none focus:ring-2 focus:ring-emerald-500`}
      />
    </div>
  );
}
