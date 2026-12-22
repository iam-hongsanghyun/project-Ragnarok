import { useEffect } from 'react';
import type { WorkingModel } from 'features/core/session/useWorkingModel';
import { readCustomDslFromModel, writeCustomDslToModel } from 'features/modules/constraints/logic/custom';
import { readPathwayConfigFromModel, samePathwayConfig, writePathwayConfigToModel } from 'features/run/options/logic/pathway';
import { readRollingConfigFromModel, sameRollingConfig, writeRollingConfigToModel } from 'features/run/options/logic/rolling';
import { readSamplingConfigFromModel, sameSamplingConfig, writeSamplingConfigToModel } from 'features/run/options/logic/sampling';
import { readCarbonLibraryFromModel, sameCarbonLibrary, writeCarbonLibraryToModel } from './logic/carbonLibrary';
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
  const { pathwayConfig, rollingConfig, samplingConfig, customDsl, carbonLibrary } = runControls;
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

  useEffect(() => {
    setModel((current) => {
      if (readCustomDslFromModel(current) === customDsl) return current;
      requestStaticResync();
      return writeCustomDslToModel(current, customDsl);
    });
  }, [customDsl, requestStaticResync, setModel]);

  useEffect(() => {
    setModel((current) => {
      const next = writeScenarioCatalogToModel(current, scenarioCatalog);
      if (sameScenarioCatalog(readScenarioCatalogFromModel(current), scenarioCatalog)) return current;
      requestStaticResync();
      return next;
    });
  }, [scenarioCatalog, requestStaticResync, setModel]);

  // Persist the carbon-schedule library into its model sheet (travels with export).
  useEffect(() => {
    setModel((current) => {
      const next = writeCarbonLibraryToModel(current, carbonLibrary);
      if (sameCarbonLibrary(readCarbonLibraryFromModel(current), carbonLibrary)) return current;
      requestStaticResync();
      return next;
    });
  }, [carbonLibrary, requestStaticResync, setModel]);
}
