/** What the files have in the app: the inputs behind the commands of the file row, the PyPSA dialog, and the Welcome page. */
import React from 'react';
import type { AppParts, AppPiece, PlainView } from 'app/shell/tabs/appParts';
import { PypsaIoDialog } from './pypsa_io/PypsaIoDialog';
import { WelcomeView } from './WelcomeView';

function FileInputs({ app: { workbookFile, projectFiles, pypsaFiles } }: { app: AppParts }) {
  return (
    <>
      <input ref={workbookFile.fileInputRef} type="file" accept=".xlsx,.xls,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet,application/vnd.ms-excel" hidden onChange={workbookFile.handleImport} />
      <input ref={projectFiles.projectImportInputRef} type="file" accept=".db,.sqlite,.sqlite3,.zip,application/zip,.xlsx,.xls,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet,application/vnd.ms-excel" hidden onChange={projectFiles.handleImportProject} />
      <input ref={pypsaFiles.csvFolderImportInputRef} type="file" accept=".zip,application/zip" hidden onChange={pypsaFiles.handleImportCsvFolder} />
      <input ref={pypsaFiles.netcdfImportInputRef} type="file" accept=".nc" hidden onChange={pypsaFiles.handleImportNetcdf} />
      <input ref={pypsaFiles.hdf5ImportInputRef} type="file" accept=".h5,.hdf5" hidden onChange={pypsaFiles.handleImportHdf5} />
    </>
  );
}

export const appPieces: readonly AppPiece[] = [
  { id: 'file-inputs', order: 1, place: 'over', render: (app) => <FileInputs app={app} /> },
  { id: 'pypsa-io', order: 40, place: 'over', render: ({ pypsaFiles, showToast }) => (
    <PypsaIoDialog
      open={pypsaFiles.pypsaIoOpen}
      onClose={() => pypsaFiles.setPypsaIoOpen(false)}
      onImported={pypsaFiles.handlePypsaIoImported}
      onExport={pypsaFiles.handlePypsaIoExport}
      showToast={showToast}
    />
  ) },
];

export const plainViews: readonly PlainView[] = [
  { tab: 'Welcome', render: (app) => (
    <WelcomeView
      onNavigate={app.views.setTab}
      onStartScratch={app.projectFiles.handleStartFromScratch}
      onLoadExample={app.projectFiles.handleLoadExample}
      onLoadStarterPack={app.importedFragments.handleLoadStarterPack}
    />
  ) },
];
