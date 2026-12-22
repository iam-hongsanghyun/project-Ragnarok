import { JournalView } from 'features/core/journal/JournalView';
import { QueueView } from 'features/run/queue/QueueView';
import type { RunQueue } from 'features/run/queue/useRunQueue';
import { ViewPaneHeader } from 'shared/components/primitives';
import { HistoryView } from './HistoryView';
import type { OpenRun } from './useOpenRun';
import type { StoredRuns } from './useStoredRuns';

export type HistorySubTab = 'Queue' | 'History' | 'Edits';

/** The History view: the queue, the stored runs and the journal of edits. */
export function HistoryTab({ subTab: historySubTab, onSubTabChange: setHistorySubTab, runQueue, storedRuns, openRun, onSessionChanged }: {
  subTab: HistorySubTab;
  onSubTabChange: (subTab: HistorySubTab) => void;
  runQueue: RunQueue;
  storedRuns: StoredRuns;
  openRun: OpenRun;
  onSessionChanged: () => Promise<void>;
}) {
  const {
    queueJobs, queueConcurrency, queueCpuCount, handleSetQueueConcurrency, handleCancelQueueItem, handleRerunQueueItem, handleImportQueueItem,
    handleDeleteQueueItem,
  } = runQueue;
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
              className={`subnav-btn${historySubTab === 'Queue' ? ' subnav-btn--active' : ''}`}
              onClick={() => setHistorySubTab('Queue')}
            >
              Queue{queueJobs.length > 0 ? ` (${queueJobs.length})` : ''}
            </button>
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
        ) : historySubTab === 'Queue' ? (
          <QueueView
            jobs={queueJobs}
            concurrency={queueConcurrency}
            cpuCount={queueCpuCount}
            onSetConcurrency={(n) => void handleSetQueueConcurrency(n)}
            onCancel={handleCancelQueueItem}
            onRerun={handleRerunQueueItem}
            onImport={handleImportQueueItem}
            onDelete={handleDeleteQueueItem}
          />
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
