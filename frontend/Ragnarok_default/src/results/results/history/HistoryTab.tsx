import { JournalView } from 'app/journal/JournalView';
import { usePersistedState } from 'app/hooks/usePersistedState';
import { ViewPaneHeader } from 'app/components/primitives';
import { HistoryView } from './HistoryView';
import type { OpenRun } from './useOpenRun';
import type { StoredRuns } from 'app/runs/useStoredRuns';

type HistorySubTab = 'History' | 'Edits';

/** The History view: the stored runs and the journal of edits. The queue is in Run, Queue. */
export function HistoryTab({ storedRuns, openRun, onSessionChanged }: {
  storedRuns: StoredRuns;
  openRun: OpenRun;
  onSessionChanged: () => Promise<void>;
}) {
  const [historySubTab, setHistorySubTab] = usePersistedState<HistorySubTab>('ui:history-subtab', 'History');
  const {
    backendRuns, refreshBackendRuns, convertingImports, runActivity, handleRenameBackendRun, handleDownloadBackendXlsx, handleExportBackendProject,
    handleDeleteBackendRuns,
  } = storedRuns;
  const { resultImportInputRef, handleOpenBackendRun, handleViewSelectedRuns } = openRun;
  return (
    <div className="analytics-view">
      <div className="analytics-view-main">
        <ViewPaneHeader variant="analytics">
          <nav className="subnav">
            <button
              className={`subnav-btn${historySubTab === 'History' ? ' subnav-btn--active' : ''}`}
              onClick={() => setHistorySubTab('History')}
            >
              History
            </button>
            <button
              className={`subnav-btn${historySubTab === 'Edits' ? ' subnav-btn--active' : ''}`}
              onClick={() => setHistorySubTab('Edits')}
            >
              Edits
            </button>
          </nav>
        </ViewPaneHeader>
        {historySubTab === 'Edits' ? (
          <JournalView onSessionChanged={onSessionChanged} />
        ) : (
          <HistoryView
            backendRuns={backendRuns}
            onViewSelected={handleViewSelectedRuns}
            onImportBackendRun={(name) => void handleOpenBackendRun(name, { asProject: true, restoreConstraints: true })}
            onImportResult={() => resultImportInputRef.current?.click()}
            convertingImports={convertingImports}
            runActivity={runActivity}
            onDownloadBackendXlsx={handleDownloadBackendXlsx}
            onExportBackendProject={handleExportBackendProject}
            onDeleteBackendRuns={handleDeleteBackendRuns}
            onRenameBackendRun={(name, newName) => void handleRenameBackendRun(name, newName)}
            onReload={() => void refreshBackendRuns()}
          />
        )}
      </div>
    </div>
  );
}
