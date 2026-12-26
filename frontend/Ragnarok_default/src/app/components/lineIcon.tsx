/**
 * Shared 20×20 line-icon frame for the glyphs of the views.
 *
 * stroke = currentColor so the icon inherits the button's active/hover colour.
 * Used by the `menu.tsx` of every function folder: one frame, so all icons look alike in the menus.
 */
import React from 'react';

export function lineIcon(children: React.ReactNode): React.ReactNode {
  return (
    <svg
      viewBox="0 0 20 20"
      width="18"
      height="18"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.6"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      {children}
    </svg>
  );
}
