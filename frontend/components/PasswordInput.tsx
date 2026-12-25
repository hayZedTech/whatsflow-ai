"use client";

import React, { useState } from "react";

interface PasswordInputProps extends Omit<React.InputHTMLAttributes<HTMLInputElement>, "type"> {
  wrapperClassName?: string;
  preventAutofill?: boolean;
}

export default function PasswordInput({
  wrapperClassName = "",
  className = "",
  disabled,
  preventAutofill = false,
  autoComplete,
  readOnly,
  onFocus,
  onPointerDown,
  ...props
}: PasswordInputProps) {
  const [visible, setVisible] = useState(false);
  const [armed, setArmed] = useState(!preventAutofill);

  return (
    <div className={`relative ${wrapperClassName}`}>
      <input
        {...props}
        type={visible ? "text" : "password"}
        disabled={disabled}
        readOnly={readOnly ?? (preventAutofill && !armed)}
        autoComplete={preventAutofill ? autoComplete || "one-time-code" : autoComplete}
        data-lpignore={preventAutofill ? "true" : undefined}
        data-1p-ignore={preventAutofill ? "true" : undefined}
        data-bwignore={preventAutofill ? "true" : undefined}
        data-form-type={preventAutofill ? "other" : undefined}
        onPointerDown={(e) => {
          if (preventAutofill && !armed) setArmed(true);
          onPointerDown?.(e);
        }}
        onFocus={(e) => {
          if (preventAutofill && !armed) setArmed(true);
          onFocus?.(e);
        }}
        className={`${className} pr-10`}
      />
      <button
        type="button"
        disabled={disabled}
        tabIndex={-1}
        onClick={() => setVisible((prev) => !prev)}
        aria-label={visible ? "Hide value" : "Show value"}
        title={visible ? "Hide" : "Show"}
        className="absolute inset-y-0 right-0 flex items-center px-3 text-gray-400 hover:text-gray-700 dark:text-slate-400 dark:hover:text-white transition-colors cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed"
      >
        {visible ? (
          <svg className="w-4 h-4" fill="none" stroke="currentColor" strokeWidth={2} viewBox="0 0 24 24">
            <path
              strokeLinecap="round"
              strokeLinejoin="round"
              d="M3.98 8.223A10.477 10.477 0 001.934 12C3.226 16.338 7.244 19.5 12 19.5c.993 0 1.953-.138 2.863-.395M6.228 6.228A10.45 10.45 0 0112 4.5c4.756 0 8.773 3.162 10.065 7.498a10.523 10.523 0 01-4.293 5.774M6.228 6.228L3 3m3.228 3.228l3.65 3.65m7.894 7.894L21 21m-3.228-3.228l-3.65-3.65m0 0a3 3 0 10-4.243-4.243m4.242 4.242L9.88 9.88"
            />
          </svg>
        ) : (
          <svg className="w-4 h-4" fill="none" stroke="currentColor" strokeWidth={2} viewBox="0 0 24 24">
            <path
              strokeLinecap="round"
              strokeLinejoin="round"
              d="M2.036 12.322a1.012 1.012 0 010-.639C3.423 7.51 7.36 4.5 12 4.5c4.638 0 8.573 3.007 9.963 7.178.07.207.07.431 0 .639C20.577 16.49 16.64 19.5 12 19.5c-4.638 0-8.573-3.007-9.963-7.178z"
            />
            <path
              strokeLinecap="round"
              strokeLinejoin="round"
              d="M15 12a3 3 0 11-6 0 3 3 0 016 0z"
            />
          </svg>
        )}
      </button>
    </div>
  );
}
