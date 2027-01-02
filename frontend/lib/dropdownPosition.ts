import type { CSSProperties } from "react";

export interface ViewportDropdownPosition {
  left: number;
  width: number;
  top?: number;
  bottom?: number;
  maxHeight: number;
  openUp: boolean;
}

/**
 * Compute viewport-clamped `fixed` coordinates for a dropdown anchored to a
 * trigger element so it never clips off the left, right, top, or bottom edge
 * on narrow mobile screens or wrapped toolbars.
 */
export function computeViewportDropdownPosition(
  triggerRect: DOMRect,
  options?: {
    preferredWidth?: number;
    estimatedHeight?: number;
    gap?: number;
    margin?: number;
  }
): ViewportDropdownPosition {
  const margin = options?.margin ?? 12;
  const gap = options?.gap ?? 6;
  const preferredWidth = options?.preferredWidth ?? 256;
  const estimatedHeight = options?.estimatedHeight ?? 280;

  const viewportW = typeof window !== "undefined" ? window.innerWidth : 390;
  const viewportH = typeof window !== "undefined" ? window.innerHeight : 844;

  const width = Math.max(160, Math.min(preferredWidth, viewportW - margin * 2));
  const idealLeft = triggerRect.right - width;
  const maxLeft = Math.max(margin, viewportW - width - margin);
  const left = Math.max(margin, Math.min(idealLeft, maxLeft));

  const spaceBelow = viewportH - triggerRect.bottom - gap - margin;
  const spaceAbove = triggerRect.top - gap - margin;
  const openUp = spaceBelow < Math.min(estimatedHeight, 260) && spaceAbove > spaceBelow;

  if (openUp) {
    return {
      left,
      width,
      bottom: Math.max(margin, viewportH - triggerRect.top + gap),
      maxHeight: Math.max(140, spaceAbove),
      openUp: true,
    };
  }

  return {
    left,
    width,
    top: Math.max(margin, triggerRect.bottom + gap),
    maxHeight: Math.max(140, spaceBelow),
    openUp: false,
  };
}

export function viewportDropdownStyle(pos: ViewportDropdownPosition): CSSProperties {
  return {
    position: "fixed",
    left: pos.left,
    width: pos.width,
    maxHeight: pos.maxHeight,
    ...(pos.openUp ? { bottom: pos.bottom } : { top: pos.top }),
  };
}
