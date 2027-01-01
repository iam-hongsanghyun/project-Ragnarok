import { useEffect } from 'react';
import type { WorkingModel } from 'app/session/useWorkingModel';
import { readPathwayConfigFromModel, samePathwayConfig, writePathwayConfigToModel } from 'app/run_settings/logic/pathway';
import { readRollingConfigFromModel, sameRollingConfig, writeRollingConfigToModel } from 'app/run_settings/logic/rolling';
import { readSamplingConfigFromModel, sameSamplingConfig, writeSamplingConfigToModel } from 'app/run_settings/logic/sampling';
import { writeModelSettings } from './logic/modelSettings';
import { readScenarioCatalogFromModel, sameScenarioCatalog, writeScenarioCatalogToModel } from './logic/scenarios';
import type { RunControls } from './useRunControls';
import type { Scenarios } from './useScenarios';

/** Writes the run's configuration into the RAGNAROK_* sheets of the model, so it travels with the workbook. */
export function useConfigSheets({
  workingModel, runControls, scenarios,
}: {
  workingModel: WorkingModel;
  runControls: RunControls;
  scenarios: Scenarios;
}) {
  const { setModel, requestStaticResync } = workingModel;
  const { pathwayConfig, rollingConfig, samplingConfig, modelSettings } = runControls;
  const { scenarioCatalog } = scenarios;

  // Config writes land in RAGNAROK_* model sheets; when one actually changes,
  // request a static-merge resync so the backend session (the source of truth)
  // carries the new config too — not just the in-memory mirror.
  useEffect(() => {
    setModel((current) => {
      const next = writePathwayConfigToModel(current, pathwayConfig);
      if (samePathwayConfig(readPathwayConfigFromModel(current), pathwayConfig)) return current;
      requestStaticResync();
      return next;
    });
  }, [pathwayConfig, requestStaticResync, setModel]);

  useEffect(() => {
    setModel((current) => {
      const next = writeRollingConfigToModel(current, rollingConfig);
      if (sameRollingConfig(readRollingConfigFromModel(current), rollingConfig)) return current;
      requestStaticResync();
      return next;
    });
  }, [rollingConfig, requestStaticResync, setModel]);

  useEffect(() => {
    setModel((current) => {
      const next = writeSamplingConfigToModel(current, samplingConfig);
      if (sameSamplingConfig(readSamplingConfigFromModel(current), samplingConfig)) return current;
      requestStaticResync();
      return next;
    });
  }, [samplingConfig, requestStaticResync, setModel]);

  // What a function keeps in a sheet of its own: the custom constraints, the carbon schedules.
  useEffect(() => {
    setModel((current) => {
      const next = writeModelSettings(current, modelSettings);
      if (next !== current) requestStaticResync();
      return next;
    });
  }, [modelSettings, requestStaticResync, setModel]);

  useEffect(() => {
    setModel((current) => {
      const next = writeScenarioCatalogToModel(current, scenarioCatalog);
      if (sameScenarioCatalog(readScenarioCatalogFromModel(current), scenarioCatalog)) return current;
      requestStaticResync();
      return next;
    });
  }, [scenarioCatalog, requestStaticResync, setModel]);
}
