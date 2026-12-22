import type { RunQueue } from 'features/run/queue/useRunQueue';
import { ResumeTutorialButton } from 'features/training/ResumeTutorialButton';
import { TourButton } from 'features/training/tour/TourButton';
import type { Training } from 'features/training/useTraining';
import { RunResults } from 'lib/types';
import { AreaMenus, FileMenu, SingleViews } from './MenuBar';
import type { ValidationResult } from './MenuBar';
import { RagnarokLogo } from './RagnarokLogo';
import type { Views } from './useViews';

/** Layout: [Brand] [areas]   …spacer…   [queue] [tutorial] [file] <status> [Training] [Plugins] [Settings] [Run]
 * The menus of the areas are the only way to switch views. Clear and Clear cache sit in the file menu;
 * the other file operations live in the Model view's toolbar. */
export function TopBar({
  views, training, runQueue, filename, status, runMeta, validateResult, pluginCount, sendingModel, onClear, onClearCache, onOpenQueue, onRun,
}: {
  views: Views;
  training: Training;
  runQueue: RunQueue;
  filename: string;
  status: string;
  runMeta: RunResults['runMeta'] | undefined;
  validateResult: ValidationResult | null;
  pluginCount: number;
  /** The model is on its way to the backend: Run waits for it. */
  sendingModel: boolean;
  onClear: () => void;
  onClearCache: () => void;
  onOpenQueue: () => void;
  onRun: () => void;
}) {
  const { tab, setTab, viewGroups } = views;
  const { activeQueueJobs } = runQueue;
  return (
    <header className="topbar">
      <div className="topbar-left">
        <button
          type="button"
          className="topbar-brand topbar-brand--button"
          onClick={() => setTab('Welcome')}
          title="Go to Welcome page"
          aria-label="Go to Welcome page"
        >
          <RagnarokLogo size={18} title="" className="topbar-brand-mark" />
          <span className="topbar-brand-name">Ragnarok</span>
        </button>
        <AreaMenus
          areas={viewGroups.areas}
          tab={tab}
          onTabChange={setTab}
          validateResult={validateResult}
          pluginCount={pluginCount}
        />
      </div>
      <div className="topbar-right">
        {activeQueueJobs.length > 0 && (
          <button
            className="tb-btn topbar-queue"
            onClick={onOpenQueue}
            title="Open the run queue"
          >
            <span className="topbar-spinner" />
            {activeQueueJobs.some((j) => j.status === 'running') ? 'Running' : 'Queued'} ({activeQueueJobs.length})
          </button>
        )}
        <ResumeTutorialButton training={training} tab={tab} setTab={setTab} />
        <TourButton />
        <FileMenu
          filename={filename}
          entries={[
            { id: 'clear', label: 'Clear', hint: 'Remove the loaded model (frontend + backend), keep settings', onSelect: onClear },
            { id: 'clear-cache', label: 'Clear cache', hint: 'Remove the loaded model AND wipe every persisted UI preference', onSelect: onClearCache },
          ]}
        />
        {/* runMeta is absent on reconstructed bundles (imported projects /
            light restored runs) — an unguarded read here crashed the whole
            app at boot when such a run was the restored one. */}
        {runMeta && (
          <span className="topbar-run-meta">{runMeta.snapshotCount} snaps · {Number((runMeta.snapshotWeight ?? 1).toFixed(2))}h</span>
        )}
        <span className="topbar-status" title={status}>{status}</span>
        <SingleViews
          views={viewGroups.single}
          tab={tab}
          onTabChange={setTab}
          validateResult={validateResult}
          pluginCount={pluginCount}
        />
        <button
          className="run-button"
          data-tour="run-button"
          onClick={onRun}
          disabled={sendingModel}
          title={sendingModel
            ? 'Sending the model to the backend - Run is available when that finishes'
            : 'Queue a run (runs execute one at a time)'}
        >
          Run
        </button>
      </div>
    </header>
  );
}
