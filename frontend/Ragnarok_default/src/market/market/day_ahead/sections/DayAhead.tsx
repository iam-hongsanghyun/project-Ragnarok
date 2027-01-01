/**
 * Day-ahead and real time: each rolling window is planned on a forecast and then operated, interval by interval, with the actual values.
 */
import React from 'react';
import { DayAheadConfig, RollingHorizonConfig } from 'app/types';
import { OptionalNumber } from 'market/market/reserves/sections/Products';
import { defaultDayAheadConfig } from 'run/scenarios/logic/scenarios';
import { SectionTab, SectionTabs } from 'app/components/primitives';

export interface DayAheadSectionProps {
  dayAheadConfig: DayAheadConfig;
  onDayAheadConfigChange: (config: DayAheadConfig) => void;
  rollingConfig: RollingHorizonConfig;
}

type NumberKey = { [K in keyof DayAheadConfig]: DayAheadConfig[K] extends number | null ? K : never }[keyof DayAheadConfig];

export function DayAheadSection({ dayAheadConfig, onDayAheadConfigChange, rollingConfig }: DayAheadSectionProps) {
  const cfg = { ...defaultDayAheadConfig(), ...dayAheadConfig };
  const set = (patch: Partial<DayAheadConfig>) => onDayAheadConfigChange({ ...cfg, ...patch });
  // The two shapes of the error are asked for only where there is an error.
  const hasError = [cfg.loadErrorPct, cfg.windErrorPct, cfg.solarErrorPct, ...Object.values((cfg as { carrierErrorPct?: Record<string, number | null> }).carrierErrorPct ?? {})].some((v) => (v ?? 0) > 0);
  const field = (key: NumberKey, label: string, hint?: string) => (
    <OptionalNumber key={key} label={label} hint={hint} value={cfg[key]} placeholder={String(defaultDayAheadConfig()[key] ?? (hasError ? 'needed' : 'not stated'))}
      onChange={(value) => set({ [key]: value ?? defaultDayAheadConfig()[key] })} />
  );
  const toggle = (label: string, on: boolean, change: (on: boolean) => void, off = 'Off', yes = 'On') => (
    <div className="sg-setting-row">
      <label className="sg-setting-label">{label}</label>
      <div className="sg-btn-row">
        <button className={`tb-btn sg-solver-btn${!on ? '' : ' tb-btn--muted'}`} aria-pressed={!on} onClick={() => change(false)}>{off}</button>
        <button className={`tb-btn sg-solver-btn${on ? '' : ' tb-btn--muted'}`} aria-pressed={on} onClick={() => change(true)}>{yes}</button>
      </div>
    </div>
  );

  return (
    <section className="constraints-workspace-section">
      <header className="constraints-workspace-section-header">
        <h3>Day-ahead and real time</h3>
        <p>
          Each rolling window is solved twice. Day-ahead uses the forecast of load, wind and solar and fixes which slow units are on.
          Real time then solves the same hours in short intervals with the actual values. The results of the run are those of real time;
          the Day-ahead card compares the two.
        </p>
      </header>
      {toggle('Mode', cfg.enabled, (enabled) => set({ enabled }))}
      {!rollingConfig.enabled && (
        <p className="sg-setting-hint"><strong>Needs Rolling horizon.</strong> Each rolling window is one day-ahead decision, for example 24 hours. It cannot be combined with market simulation.</p>
      )}
      {cfg.enabled && (
        <SectionTabs id="dayAhead" label="Day-ahead and real time">
          <SectionTab id="forecast" label="Forecast error">
            <p className="sg-setting-hint">
              Standard deviation, in % of the actual value. A load or generator with a column in the sheet RAGNAROK_ForecastLoad (MW) or
              RAGNAROK_ForecastAvailability (share of capacity) uses that forecast instead.
            </p>
            {field('loadErrorPct', 'Load (%)')}
            {field('windErrorPct', 'Wind (%)', 'Generators whose carrier name contains "wind".')}
            {field('solarErrorPct', 'Solar (%)', 'Generators whose carrier name contains "solar" or "pv".')}
            {field('errorPersistence', 'Persistence from hour to hour (0 to 1)', '0: every hour is drawn on its own. Near 1: an error lasts for many hours.')}
            {field('errorCorrelation', 'Correlation between assets (0 to 1)', 'How far the loads, wind farms or solar farms are wrong together.')}
            {field('seed', 'Random seed')}
          </SectionTab>
          <SectionTab id="realTime" label="Real time">
            <OptionalNumber label="Interval (hours)" placeholder="one snapshot" value={cfg.intervalHours} onChange={(intervalHours) => set({ intervalHours })} />
            <OptionalNumber label="Look-ahead (hours)" placeholder="to the end of the window" value={cfg.lookaheadHours}
              hint="How far each real-time solve looks past its interval. With a number, storage follows its day-ahead level."
              onChange={(lookaheadHours) => set({ lookaheadHours })} />
            {cfg.lookaheadHours != null && field('storageBandPct', 'Storage price band (%)',
              'Storage may leave its day-ahead level when prices differ from the day-ahead value of stored energy by more than this.')}
            {field('knownHours', 'Actual values known ahead (hours)', 'After the interval. Later hours keep the day-ahead forecast.')}
            {field('slowMinUpHours', 'Slow units: minimum up time of at least (hours)',
              'These committable units keep their day-ahead on/off state. The column day_ahead_slow (true or false) on the generators or links sheet overrides it for one unit.')}
            {field('reserveHeldPct', 'Reserve still held (%)', 'Share of the reserve requirement that stays unused in the interval being settled. 0: all of it may serve the error.')}
            {toggle('Sampled outages', cfg.outages === 'surprise', (on) => set({ outages: on ? 'surprise' : 'known' }), 'Known day-ahead', 'Known when they begin')}
            {toggle('Prices for on/off runs', cfg.pricing, (pricing) => set({ pricing }))}
            <p className="sg-setting-hint">Solves each on/off problem once more with the units fixed, to get prices. Without it there is no settlement.</p>
          </SectionTab>
        </SectionTabs>
      )}
    </section>
  );
}
