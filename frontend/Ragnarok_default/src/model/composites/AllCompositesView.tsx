/** AllCompositesView — the composite builder without a filter: the plants of every part, and those from a file, which have no type. */
import React from 'react';
import { CompositesView, type CompositesHostProps } from 'app/composites/CompositesView';
import { CofiringRules } from 'generation/plants/CofiringRules';
import { P2XRules } from 'demand/p2x/P2XRules';
import { P2XRunResults } from 'demand/p2x/P2XRunResults';

const RULES = [CofiringRules, P2XRules];
const RUN_RESULTS = [P2XRunResults];

export function AllCompositesView(props: CompositesHostProps) {
  return <CompositesView {...props} rules={RULES} runResults={RUN_RESULTS} />;
}
