/** What this function offers to the others (docs/screen-register.md). */
import React from 'react';
import type { AppPiece } from 'app/shell/tabs/appParts';
import { MasterModelDialog } from './MasterModelDialog';

export { MasterModelDialog };

export const appPieces: readonly AppPiece[] = [
  { id: 'master-model', order: 50, place: 'over', render: (app) => (
    <MasterModelDialog
      open={app.dialog === 'masterModel'}
      onClose={() => app.setDialog(null)}
      onDerived={app.projectFiles.handleMasterDerived}
      showToast={app.showToast}
    />
  ) },
];
