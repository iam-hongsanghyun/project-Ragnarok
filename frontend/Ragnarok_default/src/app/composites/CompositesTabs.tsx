/** The composite builder of the open tab: every composite, or those of one part. Nothing on any other tab. */
import React from 'react';
import { allOf } from 'app/register/register';
import { CompositesView, type CompositeRulesProps, type CompositeRunResultsProps, type CompositesHostProps } from './CompositesView';

/** What a part of the power system brings to the builder. Its function states it in `offers.ts` (`compositeParts`). */
export interface CompositePart {
  /** Its place among the blocks of the other parts. */
  order: number;
  /** The part whose plant types the server lists. */
  part: string;
  /** The tab where only its plants are shown. */
  tab: string;
  /** Blocks of the Rules section. */
  rules?: Array<React.ComponentType<CompositeRulesProps>>;
  /** Blocks under the results table of a run. */
  runResults?: Array<React.ComponentType<CompositeRunResultsProps>>;
}

const NONE: never[] = [];

export function CompositesTabs({ tab, ...host }: CompositesHostProps & { tab: string }) {
  const parts = React.useMemo(() => allOf('compositeParts').sort((a, b) => a.order - b.order), []);
  // Without a filter: the plants of every part, and those from a file, which have no type.
  const all = React.useMemo(() => ({ rules: parts.flatMap((p) => p.rules ?? NONE), runResults: parts.flatMap((p) => p.runResults ?? NONE) }), [parts]);
  if (tab === 'Composites') return <CompositesView key={tab} {...host} {...all} />;
  const own = parts.find((p) => p.tab === tab);
  return own ? <CompositesView key={tab} {...host} part={own.part} rules={own.rules} runResults={own.runResults} /> : null;
}
