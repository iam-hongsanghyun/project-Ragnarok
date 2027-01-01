/**
 * Planning section — single-period vs. multi-year pathway investment.
 */
import React from 'react';
import { PathwayConfig } from 'app/types';
import { SearchableSelect } from 'app/components/SearchableSelect';
import { NumberDraftInput } from 'app/components/NumberDraftInput';
import { discountedWeight } from 'structure/horizon/logic/pathway';
import { SectionTab, SectionTabs } from 'app/components/primitives';

export interface PlanningSectionProps {
  pathwayConfig: PathwayConfig;
  onPathwayConfigChange: (config: PathwayConfig) => void;
}

export function PlanningSection({ pathwayConfig, onPathwayConfigChange }: PlanningSectionProps) {
  const [next, setNext] = React.useState<number | null>(null);
  const rate = pathwayConfig.socialDiscountRate;
  const firstPeriod = Math.min(...pathwayConfig.periods.map((p) => p.period));
  const setRate = (value: number | null) => {
    const { socialDiscountRate: _previous, ...rest } = pathwayConfig;
    onPathwayConfigChange(value === null ? rest : { ...rest, socialDiscountRate: value });
  };
  return (
    <section className="constraints-workspace-section">
      <header className="constraints-workspace-section-header">
        <h3>Multi-year planning</h3>
        <p>Single period solves one snapshot window. Pathway optimises investment + dispatch jointly across configured periods.</p>
      </header>
      <div className="sg-setting-row">
        <label className="sg-setting-label">Mode</label>
        <div className="sg-btn-row">
          <button
            className={`tb-btn sg-solver-btn${!pathwayConfig.enabled ? '' : ' tb-btn--muted'}`}
            onClick={() => onPathwayConfigChange({ ...pathwayConfig, enabled: false, planningMode: 'single_period' })}
          >
            Single period
          </button>
          <button
            className={`tb-btn sg-solver-btn${pathwayConfig.enabled ? '' : ' tb-btn--muted'}`}
            onClick={() => onPathwayConfigChange({
              ...pathwayConfig,
              enabled: true,
              planningMode: 'pathway',
            })}
          >
            Pathway
          </button>
        </div>
      </div>
      {pathwayConfig.enabled && (
        <SectionTabs id="planning" label="Multi-year planning">
          <SectionTab id="periods" label="Periods">
            <div className="sg-setting-row">
              <label className="sg-setting-label">Investment periods</label>
              <div className="sg-pathway-grid">
                <strong>Period</strong>
                <strong>Obj. weight</strong>
                <strong>Years</strong>
                <span />
                {pathwayConfig.periods.map((row, index) => (
                  <React.Fragment key={`pathway-row-${index}`}>
                    <NumberDraftInput
                      className="sg-pathway-input"
                      value={row.period}
                      onCommit={(v) => onPathwayConfigChange({
                        ...pathwayConfig,
                        periods: pathwayConfig.periods.map((item, i) =>
                          i === index ? { ...item, period: v ?? item.period } : item,
                        ),
                      })}
                    />
                    <NumberDraftInput
                      step="0.1"
                      className="sg-pathway-input"
                      disabled={rate !== undefined}
                      title={rate !== undefined ? 'From the social discount rate; the typed weight is kept for when the rate is cleared' : undefined}
                      value={rate !== undefined ? Number(discountedWeight(rate, row.period - firstPeriod, row.yearsWeight ?? 1).toPrecision(6)) : row.objectiveWeight}
                      whenEmpty={1}
                      onCommit={(v) => onPathwayConfigChange({
                        ...pathwayConfig,
                        periods: pathwayConfig.periods.map((item, i) =>
                          i === index ? { ...item, objectiveWeight: v } : item,
                        ),
                      })}
                    />
                    <NumberDraftInput
                      step="0.1"
                      className="sg-pathway-input"
                      value={row.yearsWeight}
                      whenEmpty={1}
                      onCommit={(v) => onPathwayConfigChange({
                        ...pathwayConfig,
                        periods: pathwayConfig.periods.map((item, i) =>
                          i === index ? { ...item, yearsWeight: v } : item,
                        ),
                      })}
                    />
                    <button
                      className="tb-btn tb-btn--muted sg-pathway-remove"
                      onClick={() => onPathwayConfigChange({
                        ...pathwayConfig,
                        periods: pathwayConfig.periods.filter((_, i) => i !== index),
                      })}
                    >
                      ×
                    </button>
                  </React.Fragment>
                ))}
              </div>
              <div className="sg-btn-row" style={{ marginTop: 8 }}>
                <NumberDraftInput aria-label="New period" className="sg-pathway-input" placeholder="year" value={next} onCommit={setNext} />
                <button
                  className="tb-btn"
                  disabled={next === null || pathwayConfig.periods.some((p) => p.period === next)}
                  onClick={() => {
                    if (next === null) return;
                    onPathwayConfigChange({ ...pathwayConfig, periods: [...pathwayConfig.periods, { period: next, objectiveWeight: null, yearsWeight: null }] });
                    setNext(null);
                  }}
                >
                  Add period
                </button>
              </div>
              <p className="sg-setting-hint">Type the year of the period first. An empty weight, or empty years, counts as 1.</p>
            </div>
            <div className="sg-setting-row">
              <label className="sg-setting-label" htmlFor="rs-pathway-discount">Social discount rate (%/year)</label>
              <NumberDraftInput
                id="rs-pathway-discount" className="sg-number-input" step={0.1} scale={100} value={rate} placeholder="typed weights" onCommit={setRate}
              />
              <p className="sg-setting-hint">
                Blank: each period counts in the cost with the weight typed for it. With a rate the weight is the value, at the first period, of one
                unit of money in each year the period stands for; 0 % gives the number of years.
              </p>
            </div>
          </SectionTab>
          <SectionTab id="snapshots" label="Snapshot mapping">
            <div className="sg-setting-row">
              <label className="sg-setting-label" htmlFor="rs-pathway-mapping">Snapshot mapping</label>
              <SearchableSelect
                className="sg-setting-select"
                value={pathwayConfig.snapshotMappingMode}
                options={[
                  { value: 'explicit_period_column', label: 'Use snapshots.period column' },
                  { value: 'repeat_all_snapshots', label: 'Repeat all snapshots for each period' },
                ]}
                onChange={(v) => onPathwayConfigChange({
                  ...pathwayConfig,
                  snapshotMappingMode: v as PathwayConfig['snapshotMappingMode'],
                })}
              />
              <p className="sg-setting-hint">
                Pathway runs need either a <code>period</code> column on the snapshots sheet, or repeat-all mapping.
              </p>
            </div>
          </SectionTab>
        </SectionTabs>
      )}
    </section>
  );
}
