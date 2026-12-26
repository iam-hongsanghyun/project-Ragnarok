/** P2XPlantsView — the composite builder opened from Demand: Power-to-X chains, their RFNBO rules and results. */
import React from 'react';
import { CompositesView, type CompositesHostProps } from 'app/composites/CompositesView';
import { P2XRules } from './P2XRules';
import { P2XRunResults } from './P2XRunResults';

const RULES = [P2XRules];
const RUN_RESULTS = [P2XRunResults];

export function P2XPlantsView(props: CompositesHostProps) {
  return <CompositesView {...props} part="demand" rules={RULES} runResults={RUN_RESULTS} />;
}
