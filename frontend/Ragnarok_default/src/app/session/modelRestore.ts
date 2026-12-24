import type { MutableRefObject } from 'react';
import type { WorkbookModel } from 'app/types';
import type { SessionControls } from './logic/sessionStore';

/** The run controls as they are saved with the project; the session adds which project they belong to and when. */
export type LiveControls = Omit<SessionControls, 'sessionId' | 'filename' | 'savedAt'>;

/** A model read, before anything on the screen changed: its name, and the step that takes its settings over. */
export interface OpenedModel {
  filename: string;
  /** Its own active scenario, '' when it carries none. */
  scenarioName: string;
  apply: () => void;
}

/**
 * What the parts take from a model that is loaded, and from the run controls saved with a project.
 *
 * The session loads and stores models and knows no part. It asks through this interface; `run/scenarios/useModelRestore` answers and
 * `App.tsx` hands it over. The functions keep their identity between renders as `useCallback` does.
 */
export interface ModelRestore {
  /** Reads a model that replaces the working one. `restored`: it is in the session already, so its name and the open view stay.
   *  `keepRunModes`: the same model came back from the server, so the live run modes stay. */
  openModel: (model: WorkbookModel, opts: { name?: string; restored: boolean; keepRunModes: boolean }) => OpenedModel;
  /** Takes over what someone else changed in the same model. The results, the run modes and, as far as it fits, the run window stay. */
  refreshModel: (model: WorkbookModel) => void;
  /** Sets the run controls saved with a project. `withWindow`: they were set on this model, so its window and run modes come back too. */
  applyControls: (controls: SessionControls, opts: { modelSnapshots: number; withWindow: boolean }) => void;
  /** The run controls now; a new function whenever one of them changed. */
  captureControls: () => LiveControls;
  /** The file name on the screen. */
  filename: string;
  /** The name the session holds the project under. */
  projectNameRef: MutableRefObject<string>;
  /** The project came in under another name: on the screen and in `projectNameRef`. */
  renameProject: (name: string) => void;
}
