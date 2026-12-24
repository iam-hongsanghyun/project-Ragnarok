/** What each actor decided, and why. */
import React from 'react';
import type { RunCardProps } from './cards';
import { RunTable } from './RunTable';

export function DecisionsCard({ run, done }: RunCardProps) {
  return <RunTable run={run} done={done} table="decisions" filters={['actor', 'kind', 'subject', 'step']}
    columns={['step', 'time', 'actor', 'kind', 'subject', 'place', 'quantity', 'price', 'unit', 'reason']} />;
}
