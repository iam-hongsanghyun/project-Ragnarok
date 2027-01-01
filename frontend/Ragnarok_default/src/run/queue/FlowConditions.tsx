/** Second page of the run box for a Flow: its name and how much there is to solve. The boxes hold the conditions. */
import React, { useEffect, useState } from 'react';
import { use, type Offered } from 'app/register/register';

type FlowPlan = Awaited<ReturnType<Offered<'flow.fetchFlow'>>>['plan'];
const fetchFlow = use('flow.fetchFlow');

export function FlowConditions({ place, onOpen }: { place: string; onOpen: () => void }) {
  const [plan, setPlan] = useState<FlowPlan | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    let gone = false;
    fetchFlow().then((answer) => { if (!gone) setPlan(answer.plan); })
      .catch((e: unknown) => { if (!gone) setError(e instanceof Error ? e.message : 'The plan of the Flow could not be read.'); });
    return () => { gone = true; };
  }, []);
  const solves = plan?.steps.filter((s) => s.kind === 'solve') ?? [];
  const open = solves.filter((s) => s.status !== 'cached');
  // A loop that runs until it settles is listed with its highest number of passes.
  const upTo = plan?.loops?.some((loop) => 'maxIterations' in loop) ? 'up to ' : '';
  const later = open.filter((s) => s.waitsFor?.length);
  return (
    <div className="validation-section">
      <p className="validation-section-title">Flow</p>
      {error && <p className="run-choice-problem" role="alert">{error}</p>}
      {!plan && !error && <p className="run-config-hint" role="status">Reading the plan of the Flow...</p>}
      {plan && (
        <div className="sg-scenario-summary" data-flow-plan>
          <span>{plan.flowName}</span>
          <span>{upTo}{open.length} of {solves.length} solve(s) to be made</span>
          {later.length > 0 && <span>{later.length} of them wait for the result of another</span>}
        </div>
      )}
      <p className="run-config-hint">
        What is solved already is not solved again. The conditions of each solve are in its box.
        {later.length > 0 && ' A box that waits is solved when the Flow is run again after that result is there.'}{' '}
        <button type="button" className="link-button" onClick={onOpen}>Open {place}</button>
      </p>
    </div>
  );
}
