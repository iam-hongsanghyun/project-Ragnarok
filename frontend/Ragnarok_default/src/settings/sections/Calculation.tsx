/** Calculation section: the numbers modules calculate with (app/project_settings/logic/moduleConfigs). An empty field = its default. */
import React from 'react';
import { useExperimentalSwitch } from 'app/project_settings/ExperimentalSwitch';
import { NumberDraftInput } from 'app/components/NumberDraftInput';
import { MODULE_CONFIG_FIELDS, withConfigValue, type ModuleConfigKey, type ModuleConfigs } from 'app/project_settings/logic/moduleConfigs';
import { SectionTab, SectionTabs } from 'app/components/primitives';

export interface CalculationSectionProps {
  moduleConfigs?: { [K in ModuleConfigKey]?: Partial<ModuleConfigs[K]> };
  onModuleConfigChange: <K extends ModuleConfigKey>(key: K, value: Partial<ModuleConfigs[K]>) => void;
}

/** Numbers of an experimental function: hidden with it. */
const OF_EXPERIMENTAL: readonly ModuleConfigKey[] = ['sitingScreeningConfig'];

export function CalculationSection({ moduleConfigs, onModuleConfigChange }: CalculationSectionProps) {
  const experimentalOn = useExperimentalSwitch();
  return (
    <section className="constraints-workspace-section">
      <header className="constraints-workspace-section-header">
        <h3>Calculation</h3>
        <p>Tolerances, seeds, thresholds and window lengths that change a result. An empty field takes the grey number. Saved in the project.</p>
      </header>
      <SectionTabs id="calculation" label="Calculation">
        {(Object.keys(MODULE_CONFIG_FIELDS) as ModuleConfigKey[]).filter((key) => experimentalOn || !OF_EXPERIMENTAL.includes(key)).map((key) => {
          const stored = (moduleConfigs?.[key] ?? {}) as Record<string, number | string | undefined>;
          const change = (name: string, value: number | string | null) => onModuleConfigChange(key, withConfigValue(key, moduleConfigs?.[key], name, value));
          return (
            <SectionTab key={key} id={key} label={MODULE_CONFIG_FIELDS[key].title}>
              {MODULE_CONFIG_FIELDS[key].fields.map((f) => (
                <div key={f.name} className="sg-setting-row">
                  <label className="sg-setting-label" htmlFor={`mc-${f.name}`}>{f.label}{f.unit && ` (${f.unit})`}</label>
                  <div className="sg-btn-row">
                    {f.choices ? (
                      <select id={`mc-${f.name}`} className="sg-setting-select" value={stored[f.name] ?? f.default} onChange={(e) => change(f.name, e.target.value)}>
                        {f.choices.map((c) => <option key={c} value={c}>{c}</option>)}
                      </select>
                    ) : (
                      <NumberDraftInput
                        id={`mc-${f.name}`} className="sg-num-input" min={f.min} max={f.max} integer={f.integer} step="any"
                        value={stored[f.name] as number | undefined} whenEmpty={f.default as number}
                        onCommit={(v) => change(f.name, f.name === 'xTol' && v === 0 ? null : v)}
                      />
                    )}
                  </div>
                  <p className="sg-setting-hint">{f.hint}</p>
                </div>
              ))}
            </SectionTab>
          );
        })}
      </SectionTabs>
    </section>
  );
}
