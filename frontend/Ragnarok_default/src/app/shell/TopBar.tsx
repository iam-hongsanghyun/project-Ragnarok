import type { ReactNode } from 'react';
import { RunResults } from 'app/types';
import { GroupMenus, FileMenu, SingleViews } from './MenuBar';
import type { ValidationResult } from './MenuBar';
import { RagnarokLogo } from './RagnarokLogo';
import type { ViewEntry } from './tabs/viewsOnOffer';
import type { Views } from './useViews';

/** Layout: [Brand] [groups]   …spacer…   [queue] [tutorial] [file] <status> [Training] [Plugins] [Settings] [Run]
 * The menus of the groups are the only way to switch views. Clear and Clear cache sit in the file menu;
 * the other file operations live in the Model view's toolbar. */
export function TopBar({
  views, tutorialButtons, runningMenu, filename, status, runMeta, validateResult, pluginCount, sendingModel, onClear, onClearCache, onAction, onRun,
}: {
  views: Views;
  /** Back to the open tutorial, and the tour. */
  tutorialButtons: ReactNode;
  /** The runs that wait or run, each with its Cancel; shows nothing when there is none. */
  runningMenu: ReactNode;
  filename: string;
  status: string;
  runMeta: RunResults['runMeta'] | undefined;
  validateResult: ValidationResult | null;
  pluginCount: number;
  /** The model is on its way to the backend: Run waits for it. */
  sendingModel: boolean;
  onClear: () => void;
  onClearCache: () => void;
  /** A menu entry that opens a dialog. */
  onAction: (action: NonNullable<ViewEntry['action']>) => void;
  onRun: () => void;
}) {
  const { tab, setTab, openEntry, viewGroups } = views;
  const open = (entry: ViewEntry) => (entry.action ? onAction(entry.action) : openEntry(entry));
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
        <GroupMenus
          groups={viewGroups.groups}
          tab={tab}
          onOpen={open}
          validateResult={validateResult}
          pluginCount={pluginCount}
        />
      </div>
      <div className="topbar-right">
        {runningMenu}
        {tutorialButtons}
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
          onOpen={open}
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
