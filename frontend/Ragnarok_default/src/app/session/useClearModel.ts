import { refuseInCase } from 'app/place/frame';
import { reloadPage } from 'app/project_settings/logic/reload';
import { createEmptyWorkbook } from 'app/workbook/workbook';
import { useDialog } from 'app/components/Dialog';
import { clearSessionModel } from './api/session';
import { clearSession, clearSessionModelOnly } from './logic/sessionStore';
import type { ModelLoad } from './useModelLoad';

/** Clear drops the model; Clear cache also wipes every saved preference and reloads. */
export function useClearModel({
  modelLoad, setFileHandle, setStatus,
}: {
  modelLoad: ModelLoad;
  /** The file Save writes to: a cleared model has none. */
  setFileHandle: (handle: null) => void;
  setStatus: (status: string) => void;
}) {
  const { confirm: confirmDialog } = useDialog();
  const { resetForNewModel } = modelLoad;

  /** Drop the model on both sides; settings, history and plugins stay. */
  const clearModel = async () => {
    resetForNewModel(createEmptyWorkbook(), 'untitled.xlsx');
    setFileHandle(null);
    void clearSessionModel();
    await clearSessionModelOnly();
    setStatus('Model cleared. Settings kept.');
  };

  const handleClearModel = async () => {
    if (!(await confirmDialog(
      'This removes the loaded model, every unsaved edit, and the current '
      + 'results — on both the frontend and the backend session.\n\n'
      + 'Your settings, run controls, history, and installed plugins are KEPT. '
      + '(Use "Clear cache" to also wipe settings and reload.)',
      { title: 'Clear the model?', confirmText: 'Clear model', danger: true },
    ))) return;
    // Clear the MODEL only: reset the frontend workbook + results, drop
    // the backend session model, and remove just the persisted model
    // record (controls/settings/prefs survive). No reload.
    await clearModel();
  };
  const handleClearCache = async () => {
    refuseInCase('it empties the project; do it there');
    if (!(await confirmDialog(
      'This removes:\n'
      + '  • the loaded model + every unsaved edit + every result\n'
      + '  • every persisted UI preference (column widths, panel sizes,\n'
      + '    Data-view selection, settings, run history, recent files)\n\n'
      + 'Installed plugins are KEPT (uninstall them from the Plugins tab).\n\n'
      + 'Ragnarok will reload to the Welcome page.',
      { title: 'Clear the cache?', confirmText: 'Clear cache', danger: true },
    ))) return;
    // Wipe Ragnarok-owned cache / preference keys (`pypsa.*`,
    // `ragnarok:*`, `ui:*`). Installed plugins are USER-OWNED
    // CONTENT, not cache — Clear must NOT uninstall them (same
    // PRESERVE rule as the build-id wipe in index.tsx). Plugin
    // keys live under `ragnarok:fe-plugins:`.
    try {
      const PRESERVE = ['ragnarok:fe-plugins:'];
      const doomed: string[] = [];
      for (let i = 0; i < window.localStorage.length; i += 1) {
        const key = window.localStorage.key(i);
        if (!key) continue;
        if (PRESERVE.some((p) => key.startsWith(p))) continue;
        if (
          key.startsWith('pypsa.')
          || key.startsWith('ragnarok:')
          || key.startsWith('ui:')
        ) {
          doomed.push(key);
        }
      }
      for (const key of doomed) window.localStorage.removeItem(key);
    } catch {
      /* storage unavailable */
    }
    resetForNewModel(createEmptyWorkbook(), 'untitled.xlsx');
    setFileHandle(null);
    // Drop the backend session model too (fire-and-forget; the reload
    // below doesn't depend on it).
    void clearSessionModel();
    // Wipe the persisted IndexedDB session too, and await it so the
    // delete commits before the reload (otherwise it would restore).
    await clearSession();
    // Reload so every component re-reads its now-empty persisted
    // state and the Welcome view is restored as the landing page.
    reloadPage();
  };

  return {
    clearModel, handleClearModel, handleClearCache,
  };
}
