import { usePersistedState } from 'app/hooks/usePersistedState';

/** What `NumberDraftInput` needs of a number setting; spread it into the field. */
export interface NumberField {
  value: number | null;
  whenEmpty: number;
  onCommit: (value: number | null) => void;
}

/**
 * A number of a form that is saved in the project and may be left empty.
 *
 * Returns the number to work with and the props of its field. An emptied field is stored as empty (`null`, never 0): the form
 * then works with `start`, the number it begins with, and the field shows that number in grey.
 */
export function useNumberSetting(key: string, start: number): [number, NumberField] {
  const [value, onCommit] = usePersistedState<number | null>(key, start);
  return [value ?? start, { value, whenEmpty: start, onCommit }];
}

/** The same for a number that has a setting in the project (Settings > Calculation): the form stores only what is entered here, and an empty field takes `setting`. */
export function useNumberOverride(key: string, setting: number): [number, NumberField] {
  const [value, onCommit] = usePersistedState<number | null>(key, null);
  return [value ?? setting, { value, whenEmpty: setting, onCommit }];
}
