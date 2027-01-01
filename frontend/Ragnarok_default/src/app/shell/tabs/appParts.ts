/** What the app hands to a view or a dialog of a function. `App` fills it; the function takes what it needs and states how it is drawn (docs/screen-register.md). */
import type React from 'react';
import type { useComposites } from 'app/composites/useComposites';
import type { AppSettings } from 'app/project_settings/logic/types';
import type { Offered } from 'app/register/register';
import type { OpenRun, RunBox, RunQueue, RunSubmit } from 'app/register/taken';
import type { RunControls } from 'app/run_settings/useRunControls';
import type { Scenarios } from 'app/run_settings/useScenarios';
import type { ShownRun } from 'app/runs/useShownRun';
import type { StoredRuns } from 'app/runs/useStoredRuns';
import type { useClearModel } from 'app/session/useClearModel';
import type { useModelFacts } from 'app/session/useModelFacts';
import type { ModelLoad } from 'app/session/useModelLoad';
import type { useSheetEdits } from 'app/session/useSheetEdits';
import type { useTimeAxisActions } from 'app/session/useTimeAxisActions';
import type { WorkingModel } from 'app/session/useWorkingModel';
import type { Views } from 'app/shell/useViews';
import type { WorkspaceTab } from 'app/types';
import type { ModelIssue } from 'app/validation/issue';
import type { SectionProps } from './sectionProps';
import type { FunctionMenu } from './types';

/** What a function of the app keeps for itself. Empty when the function is not installed, which only its own views never see. */
type Own<N extends 'training.useTraining' | 'data.useImportedFragments' | 'flow.useFlowFile' | 'plugins.useFrontendPlugins' | 'plugins.usePluginModelActions'> = Partial<ReturnType<Offered<N>>>;

export interface AppParts {
  views: Views;
  /** Every function in the order of the menus. */
  menus: readonly FunctionMenu[];
  /** What the sections of the pages get. */
  sections: SectionProps;
  settings: AppSettings;
  updateSettings: (patch: Partial<AppSettings>) => void;

  workingModel: WorkingModel;
  modelLoad: ModelLoad;
  facts: ReturnType<typeof useModelFacts>;
  edits: ReturnType<typeof useSheetEdits>;
  timeAxis: ReturnType<typeof useTimeAxisActions>;
  modelIssues: ModelIssue[];
  clearModel: ReturnType<typeof useClearModel>['clearModel'];
  composites: ReturnType<typeof useComposites>;
  /** Open the composite builder, on a plant when one is given; absent while experimental functions are hidden. */
  openComposites?: (plantId?: string) => void;
  /** The row the Model editor goes to, and the way to send it to one. */
  jumpTo: { sheet: string; rowIndex: number } | null;
  openRow: (sheet: string, rowIndex: number) => void;

  runControls: RunControls;
  scenarios: Scenarios;
  shownRun: ShownRun;
  storedRuns: StoredRuns;
  openRun: OpenRun;
  runQueue: RunQueue;
  runSubmit: RunSubmit;
  runBox: RunBox;
  companyRuns: ReturnType<Offered<'queue.useCompanyRuns'>>;

  projectFiles: ReturnType<Offered<'files.useProjectFiles'>>;
  workbookFile: ReturnType<Offered<'files.useWorkbookFile'>>;
  pypsaFiles: ReturnType<Offered<'files.usePypsaFiles'>>;

  training: Own<'training.useTraining'>;
  importedFragments: Own<'data.useImportedFragments'>;
  flowFile: Own<'flow.useFlowFile'>;
  plugins: Own<'plugins.useFrontendPlugins'>;
  pluginActions: Own<'plugins.usePluginModelActions'>;

  /** The dialog that a menu entry or a button opened (`FunctionMenu.action`). */
  dialog: string | null;
  setDialog: (id: string | null) => void;
  showToast: (message: string, kind?: 'success' | 'error' | 'info') => void;
}

export interface AppPiece {
  id: string;
  /** Its place among the others. */
  order: number;
  /** In the top bar, or over the view. */
  place: 'bar' | 'over';
  render: (app: AppParts) => React.ReactNode;
}
export interface PlainView { tab: WorkspaceTab; render: (app: AppParts) => React.ReactNode }
