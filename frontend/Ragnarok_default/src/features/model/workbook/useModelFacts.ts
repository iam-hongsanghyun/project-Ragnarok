import { useEffect, useMemo } from 'react';
import type { WorkingModel } from 'features/core/session/useWorkingModel';
import type { RunControls } from 'features/run/scenarios/useRunControls';
import { getBounds, getBusIndex, numberValue, setCarrierColorOverrides, stringValue } from 'lib/utils/helpers';

/** What the screens read off the working model: map geometry and the values their pickers offer. */
export function useModelFacts({ workingModel, runControls }: { workingModel: WorkingModel; runControls: RunControls }) {
  const { model } = workingModel;
  const { ownerColumn } = runControls;

  useEffect(() => {
    setCarrierColorOverrides(model.carriers ?? []);
  }, [model.carriers]);

  const bounds = useMemo(() => getBounds(model), [model.buses]);  // eslint-disable-line react-hooks/exhaustive-deps
  const busIndex = useMemo(() => getBusIndex(model), [model.buses]);  // eslint-disable-line react-hooks/exhaustive-deps
  // Carbon-readiness of the current model: how many generators use an emitting
  // carrier (co2_emissions > 0). Drives the "Apply to model" pre-check — a
  // carbon price has no effect without emitting generators.
  const carbonCheck = useMemo(() => {
    const carriers = model.carriers ?? [];
    const co2 = new Map<string, number>();
    let hasCo2Column = false;
    for (const c of carriers) {
      if ('co2_emissions' in c) hasCo2Column = true;
      const name = stringValue(c.name).trim();
      if (name) co2.set(name, numberValue(c.co2_emissions));
    }
    const generators = model.generators ?? [];
    let emittingGenerators = 0;
    for (const g of generators) {
      const carrier = stringValue(g.carrier).trim();
      if (carrier && (co2.get(carrier) ?? 0) > 0) emittingGenerators += 1;
    }
    return { emittingGenerators, hasCo2Column, totalGenerators: generators.length };
  }, [model.carriers, model.generators]);
  // Distinct values of the chosen owner column across generators + storage —
  // drives the merchant (price-taker) owner picker. The column is user-chosen
  // (e.g. `owner`, `Company`) and authored in the Model grid.
  const merchantOwners = useMemo(() => {
    const col = (ownerColumn || 'owner').trim() || 'owner';
    const seen: string[] = [];
    for (const row of [...(model.generators ?? []), ...(model.storage_units ?? [])]) {
      const owner = stringValue(row[col]).trim();
      if (owner && !seen.includes(owner)) seen.push(owner);
    }
    return seen;
  }, [model.generators, model.storage_units, ownerColumn]);
  // Distinct carrier names — drives the asset-swap (DW2) carrier pickers.
  const modelCarriers = useMemo(() => {
    const seen: string[] = [];
    for (const row of model.carriers ?? []) {
      const c = stringValue(row.name).trim();
      if (c && !seen.includes(c)) seen.push(c);
    }
    return seen;
  }, [model.carriers]);
  // Distinct bus names — drives the ESS (DW3) siting picker.
  const modelBuses = useMemo(() => {
    const seen: string[] = [];
    for (const row of model.buses ?? []) {
      const b = stringValue(row.name).trim();
      if (b && !seen.includes(b)) seen.push(b);
    }
    return seen;
  }, [model.buses]);

  return {
    bounds, busIndex, carbonCheck, merchantOwners, modelCarriers, modelBuses,
  };
}
