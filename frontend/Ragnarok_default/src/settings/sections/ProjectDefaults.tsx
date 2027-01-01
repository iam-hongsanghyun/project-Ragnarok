/**
 * Project defaults section — date format, currency, discount rate, load shedding.
 */
import React, { useState } from 'react';
import { DateFormat } from 'app/project_settings/logic/types';
import { getExperimentalEntries } from 'app/project_settings/logic/experimental';
import { CURRENCIES, SETTINGS_CONFIG, SETTINGS_DEFAULTS } from 'app/constants';
import { NumberDraftInput } from 'app/components/NumberDraftInput';
import { SearchableSelect } from 'app/components/SearchableSelect';
import { SectionTab, SectionTabs } from 'app/components/primitives';
import { use } from 'app/register/register';

const fillDiscountRate = use('check.fillDiscountRate');

interface Currency { code: string; symbol: string; name: string; }

export interface ProjectDefaultsSectionProps {
  dateFormat: DateFormat;
  onDateFormatChange: (f: DateFormat) => void;
  currencyCode: string;
  currencySymbol: string;
  onCurrencyChange: (code: string, symbol: string) => void;
  discountRate: number | null;
  onDiscountRateChange: (v: number | null) => void;
  onWorkbookChanged?: () => void;
  enableLoadShedding: boolean;
  onEnableLoadSheddingChange: (v: boolean) => void;
  loadSheddingCost: number | null;
  onLoadSheddingCostChange: (v: number | null) => void;
  showExperimental: boolean;
  onShowExperimentalChange: (v: boolean) => void;
}

export function ProjectDefaultsSection(props: ProjectDefaultsSectionProps) {
  const settingsRanges = SETTINGS_CONFIG.ranges;
  const loadSheddingOptions = SETTINGS_CONFIG.loadSheddingOptions as Array<{ value: boolean; label: string }>;
  const currencies: Currency[] = CURRENCIES;
  // Forge action: write the rate into the workbook's discount_rate column (PyPSA annuitises
  // overnight_cost with the ROW's rate; nothing is filled in at run time).
  const [fillNote, setFillNote] = useState('');
  const [filling, setFilling] = useState(false);
  const [ownCode, setOwnCode] = useState('');
  const [ownSymbol, setOwnSymbol] = useState('');
  const rate = props.discountRate ?? SETTINGS_DEFAULTS.discountRate;
  const runFill = async (overwrite: boolean) => {
    setFilling(true);
    try {
      const out = await fillDiscountRate(rate, { overwrite, apply: true });
      setFillNote(
        out.filled + out.overwritten === 0
          ? `No row needed it (${out.skipped} already carry a discount_rate).`
          : `Wrote discount_rate ${rate} into ${out.filled + out.overwritten} row(s)`
            + (out.skipped ? `; ${out.skipped} already had one.` : '.'),
      );
      props.onWorkbookChanged?.();
    } catch (e) {
      setFillNote(e instanceof Error ? e.message : 'Could not fill the discount rate.');
    } finally {
      setFilling(false);
    }
  };

  return (
    <section className="constraints-workspace-section">
      <header className="constraints-workspace-section-header">
        <h3>Project defaults</h3>
        <p>Date parsing, currency, the discount rate written into the workbook, and load-shedding backstop.</p>
      </header>

      <SectionTabs id="projectDefaults" label="Project defaults">
        <SectionTab id="formats" label="Dates and currency">
          <div className="sg-setting-row">
            <label className="sg-setting-label" htmlFor="set-date-format">Date format</label>
            <SearchableSelect
              className="sg-setting-select"
              value={props.dateFormat}
              options={[
                { value: 'auto', label: 'ISO, or the only possible reading' },
                { value: 'ymd', label: 'YYYY-MM-DD (ISO)' },
                { value: 'dmy', label: 'DD-MM-YYYY' },
                { value: 'mdy', label: 'MM-DD-YYYY' },
              ]}
              onChange={(v) => props.onDateFormatChange(v as DateFormat)}
            />
            <p className="sg-setting-hint">
              The format of dates in files you load. ISO dates are always read. With the first choice, a date that can be read two ways (03/04/2030) is refused, never guessed; so is a year of two digits. Dates are shown and written as ISO: 2030-04-03T00:00:00.
            </p>
          </div>

          <div className="sg-setting-row">
            <label className="sg-setting-label" htmlFor="set-currency">Currency</label>
            <SearchableSelect
              className="sg-setting-select"
              value={props.currencyCode}
              options={[
                ...currencies.map((c) => ({ value: c.code, label: `${c.symbol} — ${c.name} (${c.code})` })),
                ...(currencies.some((c) => c.code === props.currencyCode) ? [] : [{ value: props.currencyCode, label: `${props.currencySymbol} — ${props.currencyCode} (your own)` }]),
              ]}
              onChange={(v) => {
                const c = currencies.find((x) => x.code === v);
                if (c) props.onCurrencyChange(c.code, c.symbol);
              }}
            />
            <div className="sg-carbon-row">
              <input className="sg-carbon-input" aria-label="Your own currency code" placeholder="Code" value={ownCode} onChange={(e) => setOwnCode(e.target.value)} />
              <input className="sg-carbon-input" aria-label="Your own currency symbol" placeholder="Symbol" value={ownSymbol} onChange={(e) => setOwnSymbol(e.target.value)} />
              <button
                type="button" className="tb-btn sg-solver-btn" disabled={!ownCode.trim()}
                onClick={() => { props.onCurrencyChange(ownCode.trim(), ownSymbol.trim() || ownCode.trim()); setOwnCode(''); setOwnSymbol(''); }}
              >
                Use this currency
              </button>
            </div>
            <p className="sg-setting-hint">
              A currency that is not in the list, or a unit such as kUSD or real 2020 EUR: type a code and a symbol. It names the money in the workbook; no amount is converted.
            </p>
          </div>
        </SectionTab>
        <SectionTab id="discount" label="Discount rate">
          <div className="sg-setting-row">
            <label className="sg-setting-label" htmlFor="set-discount-rate">Discount rate</label>
            <div className="sg-carbon-row">
              <NumberDraftInput
                id="set-discount-rate"
                className="sg-carbon-input"
                min={settingsRanges.discountRate.min}
                step={settingsRanges.discountRate.step}
                value={props.discountRate}
                whenEmpty={SETTINGS_DEFAULTS.discountRate}
                onCommit={props.onDiscountRateChange}
              />
              <span className="sg-carbon-unit">(fraction)</span>
            </div>
            <p className="sg-setting-hint">
              The project discount rate (0.05 = 5% WACC). It does not change any cost at run time: PyPSA annuitises each
              row's <code>overnight_cost</code> with that row's own <code>discount_rate</code> and <code>lifetime</code>.
              Use the Forge action below to write this rate into the workbook column; a row with an overnight cost and no
              rate is refused at run time.
            </p>
            <div className="sg-btn-row">
              <button className="tb-btn sg-solver-btn" disabled={filling} onClick={() => { void runFill(false); }}>
                Fill discount_rate in rows that lack it
              </button>
              <button className="tb-btn sg-solver-btn tb-btn--muted" disabled={filling} onClick={() => { void runFill(true); }}>
                Overwrite every row
              </button>
            </div>
            {fillNote && <p className="sg-setting-hint">{fillNote}</p>}
          </div>
        </SectionTab>
        <SectionTab id="shedding" label="Load shedding">
          <div className="sg-setting-row">
            <label className="sg-setting-label">Load shedding</label>
            <div className="sg-btn-row">
              {loadSheddingOptions.map(({ value, label }) => (
                <button
                  key={String(value)}
                  className={`tb-btn sg-solver-btn${props.enableLoadShedding === value ? '' : ' tb-btn--muted'}`}
                  onClick={() => props.onEnableLoadSheddingChange(value)}
                >
                  {label}
                </button>
              ))}
            </div>
            <p className="sg-setting-hint">
              When off, supply shortfalls surface as solver infeasibility instead of being silently absorbed.
            </p>
            {props.enableLoadShedding && (
              <>
                <label className="sg-setting-label" htmlFor="set-voll" style={{ marginTop: 10 }}>
                  Value of lost load
                </label>
                <div className="sg-carbon-row">
                  <span className="sg-carbon-sym">{props.currencySymbol}</span>
                  <NumberDraftInput
                    id="set-voll"
                    className="sg-carbon-input"
                    min={settingsRanges.loadSheddingCost.min}
                    step={settingsRanges.loadSheddingCost.step}
                    value={props.loadSheddingCost}
                    whenEmpty={SETTINGS_DEFAULTS.loadSheddingCost}
                    onCommit={props.onLoadSheddingCostChange}
                  />
                  <span className="sg-carbon-unit">/MWh</span>
                </div>
              </>
            )}
          </div>
        </SectionTab>
        <SectionTab id="experimental" label="Experimental functions">
          <div className="sg-setting-row">
            <label className="sg-setting-label">
              Experimental functions
              <span className="experimental-badge" style={{ marginLeft: 8 }}>Experimental</span>
            </label>
            <div className="sg-btn-row">
              {[
                { value: false, label: 'Off' },
                { value: true, label: 'On' },
              ].map(({ value, label }) => (
                <button
                  key={String(value)}
                  type="button"
                  data-experimental-toggle={String(value)}
                  className={`tb-btn sg-solver-btn${props.showExperimental === value ? '' : ' tb-btn--muted'}`}
                  onClick={() => props.onShowExperimentalChange(value)}
                >
                  {label}
                </button>
              ))}
            </div>
            <p className="sg-setting-hint">
              Unconfirmed functions carry an Experimental mark. When off, they are not shown, and the app and MCP agents refuse their changes and calculations. A run that uses
              one is refused, also when only a sheet of it has rows. Saved projects that already use them still open and keep their data.
            </p>
            {!props.showExperimental && (
              <details className="sg-setting-hint" data-testid="experimental-hidden-count">
                <summary>{getExperimentalEntries().length} functions are hidden now</summary>
                {getExperimentalEntries().map((e) => e.label).join('; ')}.
              </details>
            )}
          </div>
        </SectionTab>
      </SectionTabs>
    </section>
  );
}
