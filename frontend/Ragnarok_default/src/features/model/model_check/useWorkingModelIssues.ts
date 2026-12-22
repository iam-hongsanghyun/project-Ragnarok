import { useEffect, useMemo, useState } from 'react';
import { getSessionMeta } from 'features/core/session/api/session';
import type { SessionSheetMeta } from 'features/core/session/api/session';
import type { WorkingModel } from 'features/core/session/useWorkingModel';
import { sessionSeriesIssues, useModelIssues } from './useModelIssues';

/** The issues of the working model: its static sheets here, its series from the sheet list of the session. */
export function useWorkingModelIssues({ workingModel }: { workingModel: WorkingModel }) {
  const { model, sessionSeriesCounts } = workingModel;

  const staticModelIssues = useModelIssues(model);
  // The browser model carries no time-series, so the series checks run against the
  // session's sheet meta (columns, row counts) - refreshed whenever the set of
  // series sheets / their row counts changes.
  const [sessionSheetMeta, setSessionSheetMeta] = useState<SessionSheetMeta[]>([]);
  useEffect(() => {
    let cancelled = false;
    void getSessionMeta()
      .then((meta) => { if (!cancelled) setSessionSheetMeta(meta.sheets ?? []); })
      .catch(() => { if (!cancelled) setSessionSheetMeta([]); });
    return () => { cancelled = true; };
  }, [sessionSeriesCounts]);
  const modelIssues = useMemo(
    () => [...staticModelIssues, ...sessionSeriesIssues(model, sessionSheetMeta)],
    [staticModelIssues, model, sessionSheetMeta],
  );

  return {
    modelIssues,
  };
}
