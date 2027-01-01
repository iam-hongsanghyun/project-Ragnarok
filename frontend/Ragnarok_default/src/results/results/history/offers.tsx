/** What this function offers to the others (docs/screen-register.md). */
import React from 'react';
import type { AppPiece } from 'app/shell/tabs/appParts';

export { useOpenRun } from './useOpenRun';

export const appPieces: readonly AppPiece[] = [
  { id: 'result-input', order: 2, place: 'over', render: (app) => (
    <input ref={app.openRun.resultImportInputRef} type="file" accept=".zip,application/zip,.xlsx,.xls,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet,application/vnd.ms-excel" hidden multiple onChange={app.openRun.handleImportResultXlsx} />
  ) },
];
