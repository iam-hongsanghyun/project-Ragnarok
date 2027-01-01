import React from 'react';
import type { GridRow } from 'app/types';

/**
 * One short line above a sheet that holds composite-owned rows (or above the composites sheet itself). The composite is opened from the
 * row (while the experimental functions are on; without them the line says why it does not open): a click on its `plant` cell (on RAGNAROK_Composites, its `name` cell) opens the edit popup; this line only says so and links to the tab.
 */
export function OwnedRowsNote({ sheet, rows, onOpenComposite }: { sheet: string; rows: GridRow[]; onOpenComposite?: () => void }) {
  const isInstanceSheet = sheet === 'RAGNAROK_Composites';
  const owned = isInstanceSheet ? rows.length : rows.filter((r) => String(r.plant ?? '').trim()).length;
  if (owned === 0) return null;
  if (!onOpenComposite) {
    return (
      <p className="model-owned-note" data-testid="owned-rows-note">
        {`${owned} ${isInstanceSheet ? 'composite(s)' : 'row(s) here belong to composites'}. Composites are an experimental function and hidden while Experimental functions are off in Settings.`}
      </p>
    );
  }
  return (
    <p className="model-owned-note" data-testid="owned-rows-note">
      {isInstanceSheet
        ? `${owned} composite(s): click a row's name to edit it in a popup, or edit a cell and apply the sheet edits.`
        : `${owned} row(s) here belong to composites; click a row's composite name (plant column) to edit it.`}
      {' '}<button type="button" className="cmp-link" onClick={onOpenComposite}>Open Composites</button>
    </p>
  );
}
