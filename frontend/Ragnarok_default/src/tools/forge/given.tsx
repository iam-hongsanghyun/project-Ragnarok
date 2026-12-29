/** Inputs of a tool that start empty: the user states them, and what is missing is named beside the button. */
import React from 'react';
import { usePersistedState } from 'app/hooks/usePersistedState';

/** A number that is saved in the project and starts empty (`null`), with the props of its field. */
export function useGivenNumber(key: string): [number | null, { value: number | null; onCommit: (value: number | null) => void }] {
  const [value, onCommit] = usePersistedState<number | null>(key, null);
  return [value, { value, onCommit }];
}

/** The labels of the inputs without a value. */
export const missingOf = (inputs: Record<string, unknown>): string[] =>
  Object.entries(inputs).filter(([, value]) => value === null || value === undefined || value === '').map(([label]) => label);

export function Missing({ names }: { names: string[] }) {
  return names.length ? <span className="sg-setting-hint">Not given: {names.join('; ')}.</span> : null;
}
