/**
 * ModelIssue shape — split from `model/check/useModelIssues.ts` so
 * lib code (build steps, exporters, etc.) can reference the shape without
 * pulling in React.
 *
 * The actual hook (`useModelIssues`) lives in
 * `model/check/useModelIssues.ts` and re-exports this type for
 * back-compatibility.
 */

export interface ModelIssue {
  sheet: string;
  rowIndex: number;
  col?: string;
  severity: 'error' | 'warning' | 'info'; // info: unusual, used as entered
  message: string;
}
