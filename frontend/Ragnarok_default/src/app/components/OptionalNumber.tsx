import React from 'react';

/** A number field; blank is null. `percent` shows a share as %. */
export function OptionalNumber({ label, value, hint, placeholder = 'none', percent = false, onChange }: {
  label: string;
  value: number | null | undefined;
  hint?: string;
  placeholder?: string;
  percent?: boolean;
  onChange: (value: number | null) => void;
}) {
  const shown = value == null ? '' : percent ? Number((value * 100).toPrecision(12)) : value;
  return (
    <div className="sg-setting-row">
      <label className="sg-setting-label">{label}
        <input type="number" className="sg-number-input" aria-label={label} min={0} step="any" placeholder={placeholder} value={shown}
          onChange={(e) => onChange(e.target.value === '' ? null : Number(e.target.value) / (percent ? 100 : 1))} />
      </label>
      {hint && <p className="sg-setting-hint">{hint}</p>}
    </div>
  );
}
