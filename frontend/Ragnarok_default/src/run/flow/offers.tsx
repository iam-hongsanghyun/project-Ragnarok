/** What this function offers to the others (docs/screen-register.md). */
import React from 'react';
import type { AppPiece } from 'app/shell/tabs/appParts';

export { useFlowFile } from './useFlowFile';
export { fetchFlow, runFlowRemote } from './api/flowApi';

export const appPieces: readonly AppPiece[] = [
  { id: 'flow-input', order: 3, place: 'over', render: (app) => (
    <input ref={app.flowFile.flowImportInputRef} type="file" accept=".json,.flow.json,application/json" hidden onChange={(e) => { void app.flowFile.handleImportFlow?.(e); }} />
  ) },
];
