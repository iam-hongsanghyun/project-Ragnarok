/** GenerationPlantsView — the composite builder opened from Generation: the plant types this part registers, and the co-firing limits. */
import React from 'react';
import { CompositesView, type CompositesHostProps } from 'app/composites/CompositesView';
import { CofiringRules } from './CofiringRules';

const RULES = [CofiringRules];

export function GenerationPlantsView(props: CompositesHostProps) {
  return <CompositesView {...props} part="generation" rules={RULES} />;
}
