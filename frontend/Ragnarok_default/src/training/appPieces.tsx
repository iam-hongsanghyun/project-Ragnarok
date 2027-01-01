/** What the tutorials and the tour have in the app: their view, the buttons of the top bar, and the walkthrough that goes on in other views. */
import React from 'react';
import type { AppParts, AppPiece } from 'app/shell/tabs/appParts';
import { ResumeTutorialButton } from './ResumeTutorialButton';
import { SpotlightOverlay } from './SpotlightOverlay';
import { hasNetwork } from './tour/engine';
import { TourButton } from './tour/TourButton';
import { TourHost } from './tour/TourHost';
import { TrainingView } from './TrainingView';
import type { Training } from './useTraining';

/** The app keeps what `useTraining` gives; it is whole here, where the function is. */
const own = (app: AppParts) => app.training as Training;

export function TrainingPage({ app }: { app: AppParts }) {
  const training = own(app);
  const { model } = app.workingModel;
  return (
    <TrainingView
      onNavigate={app.views.setTab}
      onStartGuide={training.startGuide}
      activeId={training.trainingActiveId}
      onActiveIdChange={training.setTrainingActiveId}
      progressById={training.trainingProgress}
      onProgressByIdChange={training.setTrainingProgress}
      openSection={training.trainingSection}
      onOpenSectionChange={training.setTrainingSection}
      modelSummary={{
        filename: app.scenarios.filename,
        buses: model.buses?.length ?? 0,
        generators: model.generators?.length ?? 0,
        loads: model.loads?.length ?? 0,
        snapshots: model.snapshots?.length ?? 0,
      }}
      // The banner confirms first.
      onClearModel={app.clearModel}
      onLoadExample={(id) => app.projectFiles.handleLoadExample(id, { stayOnTab: true })}
    />
  );
}

/** At the root, so that it outlives a view switch, and pointer-transparent, so that the control it rings stays clickable while it is explained. */
function Walkthrough({ app }: { app: AppParts }) {
  const { guide, setGuide, completeGuide } = own(app);
  if (!guide) return null;
  return (
    <SpotlightOverlay
      stops={guide.stops}
      index={guide.index}
      onIndexChange={(i) => setGuide((g) => (g ? { ...g, index: i } : g))}
      onClose={() => setGuide(null)}
      onComplete={completeGuide}
    />
  );
}

/** The guided tour: offers itself on the first run, driven by `tour/steps.ts`. */
function Tour({ app }: { app: AppParts }) {
  const { runBox, views } = app;
  return (
    <TourHost
      ctx={{
        tab: views.tab, hasModel: hasNetwork(app.workingModel.model), runDialogOpen: runBox.open,
        runConditionsOpen: runBox.open && runBox.page === 'conditions', activeJobs: app.runQueue.activeQueueJobs.length,
        runCount: app.storedRuns.backendRuns.length, hasResults: !!app.shownRun.displayResults,
      }}
      ready={app.workingModel.sessionBootChecked}
      onNavigate={(t) => views.setTab(t)}
    />
  );
}

export const appPieces: readonly AppPiece[] = [
  { id: 'resume-tutorial', order: 20, place: 'bar', render: (app) => <ResumeTutorialButton training={own(app)} tab={app.views.tab} setTab={app.views.setTab} /> },
  { id: 'tour-button', order: 30, place: 'bar', render: () => <TourButton /> },
  { id: 'walkthrough', order: 20, place: 'over', render: (app) => <Walkthrough app={app} /> },
  { id: 'tour', order: 30, place: 'over', render: (app) => <Tour app={app} /> },
];
