import { describe, expect, it } from '@jest/globals';
import { derivedLines, type PlantDerivedValues } from './plants';

/** As the backend sends it: a configuration with one efficiency has `minLoadEfficiency: null`. */
const derived: PlantDerivedValues = {
  configurations: {
    capacityMw: 200, plain: false, start: null,
    modes: [
      { name: '1 GT', minMw: 30, maxMw: 60, efficiency: 0.36, minLoadEfficiency: null, noLoadFuelMw: 0, incrementalHeatRate: 2.7778, rampMwPerMin: 5 },
      { name: '2 GT + ST', minMw: 90, maxMw: 200, efficiency: 0.57, minLoadEfficiency: 0.52, noLoadFuelMw: 27.6, incrementalHeatRate: 1.6164, rampMwPerMin: null },
    ],
    transitions: [{ from: 'off', to: '1 GT', cost: 500, fuelMwhTh: 0, hours: 0, outputMw: 0 }],
  },
};

describe('derivedLines of a plant with operating configurations', () => {
  it('shows a flat efficiency once and a part-load one as a range', () => {
    const lines = derivedLines(derived);
    expect(lines[1]).toContain('1 GT: 30 to 60 MW, efficiency 0.36; fuel');
    expect(lines[2]).toContain('efficiency 0.52 at minimum to 0.57 at maximum output;');
    expect(lines[2]).toContain('ramp without limit.');
    expect(lines[3]).toBe('off → 1 GT: cost 500, fuel 0 MWh_th, at once.');
  });
});
