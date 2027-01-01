import { useCallback, useEffect, useRef, useState } from 'react';
import { WorkspaceTab } from 'app/types';
import { usePersistedState } from 'app/hooks/usePersistedState';
import { findTutorial, positionInModule } from './logic/catalog';
import { clearGuideStop, emptyProgress, guideStopFor, resolveCurrentStepId, setGuideStop } from './logic/progress';
import type { Spotlight, TutorialProgress } from './logic/types';

/** The open tutorial, the progress and the running walkthrough. Called by the app, not by the Training view, because a walkthrough goes on in other views. */
export function useTraining({ setTab, openItem, openRunConditions, closeRunBox }: {
  setTab: (tab: WorkspaceTab) => void; openItem: (id: string) => void; openRunConditions: () => void; closeRunBox: () => void;
}) {
  // Training walkthrough. Lives here, not in TrainingView, so a walkthrough can
  // switch views and keep running — TrainingView unmounts the moment it does.
  // `stepId` ties the walkthrough to the tutorial step it belongs to, so the
  // stop reached can be persisted and resumed after the learner closes it to do
  // the work.
  const [guide, setGuide] = useState<{ stops: Spotlight[]; index: number; stepId?: string } | null>(null);
  // A ref: a walkthrough moves the app when its stop changes, not when the user goes to another view.
  const open = useRef(openItem);
  open.current = openItem;
  const startGuide = useCallback((stops: Spotlight[], stepId?: string, startIndex = 0) => {
    if (stops.length > 0) setGuide({ stops, index: Math.min(Math.max(startIndex, 0), stops.length - 1), stepId });
  }, []);
  // Put the app where the current walkthrough stop needs it. Navigation only —
  // switching a view and opening a dialog. Values and runs stay the learner's.
  // `dryRun` is deliberately untouched: a step may be telling them to toggle it.
  useEffect(() => {
    const stop = guide?.stops[guide.index];
    if (!stop) return;
    if (stop.item) open.current(stop.item);
    else if (stop.tab) setTab(stop.tab);
    if (stop.runDialog === 'open') openRunConditions();
    else if (stop.runDialog === 'closed') closeRunBox();
  }, [guide, openRunConditions, closeRunBox, setTab]);
  // Training state lives here, not in TrainingView: a learner spends most of a
  // tutorial in OTHER views doing the work, and the top bar has to offer a way
  // back the whole time. TrainingView is unmounted for most of that.
  const [trainingActiveId, setTrainingActiveId] = usePersistedState<string | null>('ragnarok:training:active', null);
  const [trainingProgress, setTrainingProgress] = usePersistedState<Record<string, TutorialProgress>>('ragnarok:training:progress', {});
  // The module open in the Training view. Persisted for the same reason: the
  // view unmounts while the learner does a step, and returning must reopen it.
  const [trainingSection, setTrainingSection] = usePersistedState<string | null>('ragnarok:training:section', null);
  const activeTutorial = findTutorial(trainingActiveId);
  // A stored id the catalog no longer defines would strand the learner: no chip,
  // and the Training view falls back to the picker with no explanation. Clear it.
  useEffect(() => {
    if (trainingActiveId && !findTutorial(trainingActiveId)) setTrainingActiveId(null);
  }, [trainingActiveId, setTrainingActiveId]);
  // Counted within the module, like the runner's "Step 3 of 10".
  const activeTutorialPosition = activeTutorial
    ? positionInModule(
      activeTutorial,
      resolveCurrentStepId(activeTutorial, trainingProgress[activeTutorial.id] ?? emptyProgress()),
    )
    : null;
  // Persist the stop a tutorial walkthrough reaches, so closing it to do the
  // work does not lose the stage — "Back to tutorial" resumes right there.
  useEffect(() => {
    if (!guide?.stepId || !activeTutorial) return;
    const current = trainingProgress[activeTutorial.id] ?? emptyProgress();
    if (guideStopFor(current, guide.stepId) === guide.index) return;
    setTrainingProgress({
      ...trainingProgress,
      [activeTutorial.id]: setGuideStop(current, guide.stepId, guide.index),
    });
    // trainingProgress is read, not a trigger — only the walkthrough moving matters.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [guide]);
  // A finished walkthrough should not "resume" — completion forgets the stage.
  const completeGuide = useCallback(() => {
    if (guide?.stepId && activeTutorial) {
      const current = trainingProgress[activeTutorial.id] ?? emptyProgress();
      setTrainingProgress({ ...trainingProgress, [activeTutorial.id]: clearGuideStop(current, guide.stepId) });
    }
    setGuide(null);
  }, [guide, activeTutorial, trainingProgress, setTrainingProgress]);

  return {
    guide, setGuide, startGuide, completeGuide, trainingActiveId, setTrainingActiveId, trainingProgress, setTrainingProgress, trainingSection,
    setTrainingSection, activeTutorial, activeTutorialPosition,
  };
}

export type Training = ReturnType<typeof useTraining>;
