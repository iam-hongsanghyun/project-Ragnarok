import { WorkspaceTab } from 'lib/types';
import { resumeTarget } from './logic/catalog';
import { emptyProgress } from './logic/progress';
import type { Training } from './useTraining';

/** Top bar: back to the open tutorial. A learner leaves Training to do the work and would otherwise have no way back to the step they were on. */
export function ResumeTutorialButton({ training, tab, setTab }: { training: Training; tab: WorkspaceTab; setTab: (tab: WorkspaceTab) => void }) {
  const { activeTutorial, activeTutorialPosition, trainingProgress, setTrainingSection, guide, setGuide, startGuide } = training;
  if (!activeTutorial || tab === 'Training') return null;
  return (
    <button
      type="button"
      className="topbar-training"
      onClick={() => {
        // "Back to tutorial" means back to WHERE THE LEARNER WAS: the
        // module and step they were on, not the Training front page. If a
        // walkthrough was closed mid-way on that step, resume it at that
        // stage — the overlay itself navigates to the right view.
        const target = resumeTarget(activeTutorial, trainingProgress[activeTutorial.id] ?? emptyProgress());
        setTrainingSection(target.section);
        if (guide) { setGuide(null); setTab('Training'); return; }
        const step = activeTutorial.steps.find((s) => s.id === target.stepId);
        if (step?.spotlights && target.guideStop > 0) {
          startGuide(step.spotlights, step.id, target.guideStop);
        } else {
          setTab('Training');
        }
      }}
      title={`Back to "${activeTutorial.title}"`}
    >
      Back to tutorial
      {activeTutorialPosition && (
        <span className="topbar-training__step">
          {activeTutorialPosition.index + 1}/{activeTutorialPosition.count}
        </span>
      )}
    </button>
  );
}
