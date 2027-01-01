import { describe, expect, test } from '@jest/globals';
import { filenameForScenario } from './scenarioFilename';

describe('working file name', () => {
  test('the scenario a project was loaded with does not rename the project', () => {
    expect(filenameForScenario('new_project.zip', 'High gas', 'High gas')).toBe('new_project.zip');
  });

  test('another active scenario does, and a name that carries it stays', () => {
    expect(filenameForScenario('new_project.zip', 'High gas', null)).toMatch(/^High-gas_.*\.xlsx$/);
    expect(filenameForScenario('High-gas_2026-01-01T00-00-00.xlsx', 'High gas', null)).toBe('High-gas_2026-01-01T00-00-00.xlsx');
  });
});
