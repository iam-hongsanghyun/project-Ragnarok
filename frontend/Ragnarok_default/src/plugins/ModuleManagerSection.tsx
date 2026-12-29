import React, { useEffect, useMemo, useRef, useState } from 'react';
import { ModuleConfigField, ModuleConfigTableColumn, ModuleConfigVisibleWhen, ModuleDescriptor, ModuleHostInventory, PluginFileValue, WorkbookModel } from 'app/types';
import { optionsFromRows, resolveOptionsFrom, ResolvedOption } from 'plugins/logic/options';
import { usePluginOptionsResolver } from 'plugins/pluginOptionsContext';
import { NumberDraftInput } from 'app/components/NumberDraftInput';
import { SearchableSelect } from 'app/components/SearchableSelect';
import { useDebouncedValue } from 'app/hooks/useDebouncedValue';

/** Resolved option list for a field/column: dynamic source wins, static is the fallback. */
function resolveStaticOrDynamic(
  optionsFrom: ModuleConfigField['optionsFrom'],
  staticOptions: ResolvedOption[],
  ctx: { model?: WorkbookModel; formValues?: Record<string, unknown> },
): ResolvedOption[] {
  if (!optionsFrom) return staticOptions;
  const dynamic = resolveOptionsFrom(optionsFrom, ctx);
  return dynamic.length > 0 ? dynamic : staticOptions;
}

/** Storage key for a remote (server/plugin) options or lookup spec's fetched rows. */
function remoteOptionKey(spec: { source?: string; endpoint?: string; name?: string } | undefined): string {
  if (!spec) return '';
  if (spec.source === 'plugin') return spec.name ?? spec.endpoint ?? '';
  if (spec.source === 'server') return spec.endpoint ?? '';
  return '';
}

/**
 * Fetch rows for a top-level `select`/`multi-select` field whose options come
 * from a server source. Two flavours, both returning `{rows:[...]}`:
 *
 * - `source: 'server'` — POST `{config}` to `<baseUrlField>` + `endpoint`, the
 *   FRONTEND plugin's own HTTP server (e.g. `localhost:8765`).
 * - `source: 'plugin'` — a BACKEND plugin's `options(name, …)` hook, resolved via
 *   the `PluginOptionsContext` resolver (no external server).
 *
 * Refetches only when the SOURCE config changes — not when a filter `valueFrom`
 * field changes (that just re-filters the rows client-side). Returns `[]` for
 * non-server fields. Debounced so typing doesn't refire the call per keystroke.
 */
function useServerOptions(
  spec: ModuleConfigField['optionsFrom'] | undefined,
  formValues: Record<string, unknown> | undefined,
): Array<Record<string, unknown>> {
  const resolvePlugin = usePluginOptionsResolver();
  const isServer = spec?.source === 'server' && !!spec.endpoint;
  const isPlugin = spec?.source === 'plugin' && !!resolvePlugin;
  const isRemote = isServer || isPlugin;
  const endpoint = isServer ? (spec!.endpoint as string) : '';
  const optionName = isPlugin ? (spec!.name ?? spec!.endpoint ?? '') : '';
  // Mirror the table editor's default: when the baseUrl field is unset, fall
  // back to the conventional local plugin-server address.
  const baseUrl = isServer
    ? String((formValues ?? {})[spec!.baseUrlField ?? 'backendUrl'] || 'http://127.0.0.1:8765').replace(/\/+$/, '')
    : '';
  const filterArr = spec?.filter ? (Array.isArray(spec.filter) ? spec.filter : [spec.filter]) : [];
  const filterFields = new Set(filterArr.map((f) => f.valueFrom).filter(Boolean) as string[]);
  const sourceKey = useMemo(() => {
    if (!isRemote) return '';
    const sub: Record<string, unknown> = {};
    Object.entries(formValues ?? {}).forEach(([k, v]) => { if (!filterFields.has(k)) sub[k] = v; });
    return JSON.stringify({ endpoint, optionName, sub });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [isRemote, endpoint, optionName, formValues]);
  const [rows, setRows] = useState<Array<Record<string, unknown>>>([]);
  // Debounce so typing in ANY field doesn't refire this network call on every
  // keystroke (the config is sent in the body, and a server-options field
  // re-runs whenever formValues changes). Fetch ~350 ms after typing stops.
  const debouncedKey = useDebouncedValue(sourceKey, 350);
  const debouncedBase = useDebouncedValue(baseUrl, 350);
  useEffect(() => {
    let cancelled = false;
    const apply = (r: Array<Record<string, unknown>>) => { if (!cancelled) setRows(r); };
    if (isPlugin && resolvePlugin) {
      resolvePlugin(optionName, formValues ?? {}).then(apply).catch(() => apply([]));
    } else if (isServer && debouncedBase) {
      fetch(debouncedBase + endpoint, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ config: formValues ?? {} }),
      })
        .then((r) => (r.ok ? r.json() : { rows: [] }))
        .then((j) => apply(Array.isArray(j?.rows) ? j.rows : []))
        .catch(() => apply([]));
    } else {
      setRows([]);
    }
    return () => { cancelled = true; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [debouncedKey, debouncedBase, endpoint, optionName, isServer, isPlugin]);
  return rows;
}

interface ModuleManagerSectionProps {
  inventory: ModuleHostInventory | null;
  loading: boolean;
  error: string | null;
  enabledIds: string[];
  isEnabled: (moduleId: string) => boolean;
  isEnableEligible: (module: ModuleDescriptor) => boolean;
  onToggleEnabled: (moduleId: string, enabled: boolean) => void;
  onInstall: (file: File) => void;
  onUninstall: (module: ModuleDescriptor) => void;
}

function statusLabel(module: ModuleDescriptor): string {
  if (module.status === 'ready' && module.entryExists) return 'Ready';
  if (module.status === 'incompatible') return 'Incompatible';
  return 'Invalid';
}

// ── Generic config field renderer ─────────────────────────────────────────────

interface ConfigFieldProps {
  fieldKey: string;
  field: ModuleConfigField;
  value: unknown;
  onChange: (value: unknown) => void;
  carriers?: string[];
  /** Current workbook model, for `optionsFrom: { source: 'model' }`. */
  model?: WorkbookModel;
  /** Sibling field values, used to evaluate `visibleWhen` gates and `optionsFrom: { source: 'config' }`. */
  formValues?: Record<string, unknown>;
  /**
   * Called when an `action`-typed field's button is clicked. Async — the
   * button shows a spinner while the promise is pending.
   */
  onAction?: (fieldKey: string, field: ModuleConfigField) => Promise<void>;
}

function evaluateVisibleWhen(
  gate: ModuleConfigVisibleWhen | undefined,
  formValues: Record<string, unknown> | undefined,
  schema?: Record<string, ModuleConfigField>,
): boolean {
  if (!gate) return true;
  if (!formValues) return true;
  if (gate.anyOf?.length) {
    return gate.anyOf.some((sub) => evaluateVisibleWhen(sub, formValues, schema));
  }
  if (gate.field === undefined) return true;
  const raw = formValues[gate.field];
  const resolved = raw !== undefined ? raw : schema?.[gate.field]?.default;
  // Strict equality after a tolerant coercion: matches numeric/string parity
  // the way most config form values arrive (numbers from sliders, strings
  // from selects, booleans from checkboxes).
  if (typeof gate.equals === 'boolean') return Boolean(resolved) === gate.equals;
  if (typeof gate.equals === 'number')  return Number(resolved) === gate.equals;
  return String(resolved ?? '') === String(gate.equals);
}

interface ActionFieldRowProps {
  fieldKey: string;
  field: ModuleConfigField;
  label: string;
  onAction?: (fieldKey: string, field: ModuleConfigField) => Promise<void>;
}

function ActionFieldRow({ fieldKey, field, label, onAction }: ActionFieldRowProps) {
  const [pending, setPending] = useState(false);
  const variant = field.variant ?? 'primary';
  const cls = variant === 'primary'
    ? 'primary-button sg-module-action-btn'
    : 'tb-btn sg-module-action-btn';
  const handleClick = async () => {
    if (!onAction || pending) return;
    setPending(true);
    try { await onAction(fieldKey, field); }
    finally { setPending(false); }
  };
  return (
    <div className="sg-module-config-row sg-module-config-row--action">
      <button
        type="button"
        className={cls}
        onClick={handleClick}
        disabled={pending || !onAction}
        title={!onAction ? 'Action handler not available in this context.' : field.description}
      >
        {pending
          ? <><span className="sg-module-action-spinner" aria-hidden="true" />Working…</>
          : label}
      </button>
      {field.description && (
        <p className="sg-setting-hint sg-module-action-hint">{field.description}</p>
      )}
    </div>
  );
}

export function ConfigFieldRow({ fieldKey, field, value, onChange, carriers, model, formValues, onAction }: ConfigFieldProps) {
  // Hook must run unconditionally (before any early return). No-op unless this
  // field's options come from a plugin server.
  const serverRows = useServerOptions(field.optionsFrom, formValues);
  // Options for a select/multi-select: server rows (filtered) win, then dynamic
  // model/config, then the static list.
  const selectOptions = (): ResolvedOption[] => {
    const staticOpts = (field.options ?? []).map((opt) => ({ value: String(opt.value), label: String(opt.label ?? opt.value) }));
    let opts: ResolvedOption[];
    if (field.optionsFrom?.source === 'server' || field.optionsFrom?.source === 'plugin') {
      const dyn = optionsFromRows(field.optionsFrom, serverRows, formValues);
      opts = dyn.length ? dyn : staticOpts;
    } else {
      opts = resolveStaticOrDynamic(field.optionsFrom, staticOpts, { model, formValues });
    }
    // `clearable`: a blank option lets the user reset an optional select to unset.
    if (field.clearable && field.type === 'select' && !opts.some((o) => o.value === '')) {
      opts = [{ value: '', label: field.emptyLabel ?? '— none —' }, ...opts];
    }
    return opts;
  };

  if (!evaluateVisibleWhen(field.visibleWhen, formValues)) {
    return null;
  }

  const resolved = value !== undefined ? value : field.default;
  const label = field.label ?? fieldKey;
  // The label column is a fixed-width ellipsis cut, and field descriptions have
  // no inline rendering — the native tooltip is where the full text lives.
  const labelTitle = field.description ? `${label}\n\n${field.description}` : label;

  if (field.type === 'group') {
    return (
      <div className="sg-module-config-group" role="separator" aria-label={label}>
        <span className="sg-module-config-group-label">{label}</span>
      </div>
    );
  }

  if (field.type === 'action') {
    return (
      <ActionFieldRow
        fieldKey={fieldKey}
        field={field}
        label={label}
        onAction={onAction}
      />
    );
  }

  if (field.type === 'boolean') {
    return (
      <label className="sg-module-config-row">
        <span className="sg-module-config-label" title={labelTitle}>{label}</span>
        <input
          type="checkbox"
          checked={Boolean(resolved)}
          onChange={(e) => onChange(e.target.checked)}
          style={{ width: 16, height: 16, cursor: 'pointer' }}
        />
        {field.unit && <span className="sg-module-config-unit">{field.unit}</span>}
      </label>
    );
  }

  if (field.type === 'select' && (field.options || field.optionsFrom)) {
    const opts = selectOptions();
    return (
      <label className="sg-module-config-row">
        <span className="sg-module-config-label" title={labelTitle}>{label}</span>
        <SearchableSelect
          className="sg-module-config-select"
          value={String(resolved ?? '')}
          options={opts}
          onChange={(v) => onChange(v)}
        />
      </label>
    );
  }

  if (field.type === 'multi-select' && (field.options || field.optionsFrom)) {
    // General multi-select: pick several from an option list (static, a dynamic
    // `optionsFrom` source, or a plugin server). Returns a string[].
    const options = selectOptions();
    const selected: string[] = Array.isArray(resolved)
      ? (resolved as unknown[]).map(String)
      : Array.isArray(field.default) ? (field.default as unknown[]).map(String) : [];

    const toggle = (val: string, checked: boolean) => {
      const next = checked
        ? [...selected, val]
        : selected.filter((v) => v !== val);
      onChange(next);
    };

    return (
      <div className="sg-module-config-row sg-module-config-row--carrier">
        <span className="sg-module-config-label" title={labelTitle}>{label}</span>
        {options.length > 0 ? (
          <div className="sg-carrier-select-list">
            {options.map((opt) => (
              <label key={opt.value} className="sg-carrier-select-item">
                <input
                  type="checkbox"
                  checked={selected.includes(opt.value)}
                  onChange={(e) => toggle(opt.value, e.target.checked)}
                />
                <span className="sg-carrier-select-name">{opt.label}</span>
              </label>
            ))}
          </div>
        ) : (
          <p className="sg-setting-hint" style={{ margin: 0 }}>No options available.</p>
        )}
        {options.length > 0 && (
          <p className="sg-setting-hint" style={{ margin: '4px 0 0' }}>
            {selected.length} of {options.length} selected.
          </p>
        )}
      </div>
    );
  }

  if (field.type === 'carrier-select') {
    // Current selection: value from store, else field default, else empty array
    const selected: string[] = Array.isArray(resolved)
      ? (resolved as string[])
      : Array.isArray(field.default) ? (field.default as string[]) : [];

    // Available options: workbook carriers if present, otherwise fall back to
    // the defaults so the card is usable before any workbook is loaded.
    const options: string[] = carriers && carriers.length > 0
      ? carriers
      : (Array.isArray(field.default) ? (field.default as string[]) : []);

    const toggle = (carrier: string, checked: boolean) => {
      const next = checked
        ? [...selected, carrier]
        : selected.filter((c) => c !== carrier);
      onChange(next);
    };

    return (
      <div className="sg-module-config-row sg-module-config-row--carrier">
        <span className="sg-module-config-label" title={labelTitle}>{label}</span>
        {options.length > 0 ? (
          <div className="sg-carrier-select-list">
            {options.map((carrier) => (
              <label key={carrier} className="sg-carrier-select-item">
                <input
                  type="checkbox"
                  checked={selected.includes(carrier)}
                  onChange={(e) => toggle(carrier, e.target.checked)}
                />
                <span className="sg-carrier-select-name">{carrier}</span>
              </label>
            ))}
          </div>
        ) : (
          <p className="sg-setting-hint" style={{ margin: 0 }}>
            No carriers defined in this workbook yet.
          </p>
        )}
        {carriers && carriers.length > 0 && (
          <p className="sg-setting-hint" style={{ margin: '4px 0 0' }}>
            {selected.length} of {options.length} selected as renewable.
          </p>
        )}
      </div>
    );
  }

  if (field.type === 'number' && field.min !== undefined && field.max !== undefined) {
    const stated = resolved ?? field.default;
    const num = Number(stated ?? field.min); // where the handle stands while nothing is stated
    return (
      <div className="sg-module-config-row sg-module-config-row--slider">
        <span className="sg-module-config-label" title={labelTitle}>{label}</span>
        <div className="sg-module-config-slider-row">
          <input
            type="range"
            min={field.min}
            max={field.max}
            step={field.step ?? 1}
            value={num}
            onChange={(e) => onChange(Number(e.target.value))}
            className="sg-module-config-slider"
          />
          <span className="sg-module-config-value">
            {stated === undefined || stated === null || stated === '' ? 'not set' : num}{field.unit ? <span className="sg-module-config-unit">{field.unit}</span> : null}
          </span>
        </div>
      </div>
    );
  }

  if (field.type === 'file') {
    const fileVal = resolved as PluginFileValue | undefined | null;
    const binary = field.binary === true;
    return (
      <div className="sg-module-config-row sg-module-config-row--file">
        <span className="sg-module-config-label" title={labelTitle}>{label}</span>
        <div className="sg-module-file-row">
          <label className="tb-btn sg-module-file-btn">
            {fileVal ? 'Change' : 'Select file'}
            <input
              type="file"
              accept={field.accept}
              style={{ display: 'none' }}
              onChange={(e) => {
                const file = e.target.files?.[0];
                if (!file) return;
                const reader = new FileReader();
                reader.onload = () => {
                  // For binary fields, result is a `data:<mime>;base64,<payload>`
                  // string from readAsDataURL — the plugin decodes the base64.
                  // For text fields, result is the UTF-8 decoded text.
                  onChange({ name: file.name, content: reader.result as string, mime: file.type } as PluginFileValue);
                };
                if (binary) {
                  reader.readAsDataURL(file);
                } else {
                  reader.readAsText(file);
                }
              }}
            />
          </label>
          {fileVal
            ? <span className="sg-module-file-name">{fileVal.name}</span>
            : <span className="sg-setting-hint" style={{ margin: 0 }}>No file selected</span>
          }
        </div>
      </div>
    );
  }

  if (field.type === 'table' && field.columns && field.columns.length > 0) {
    const rows: Array<Record<string, unknown>> = Array.isArray(resolved)
      ? (resolved as Array<Record<string, unknown>>)
      : (Array.isArray(field.default) ? (field.default as Array<Record<string, unknown>>) : []);
    return (
      <div className="sg-module-config-row sg-module-config-row--table">
        <span className="sg-module-config-label" title={labelTitle}>{label}</span>
        <TableEditor
          columns={field.columns}
          rows={rows}
          onChange={(next) => onChange(next)}
          maxHeight={field.maxHeight}
          model={model}
          formValues={formValues}
        />
      </div>
    );
  }

  // string / bare number
  if (field.type === 'number') {
    return (
      <label className="sg-module-config-row">
        <span className="sg-module-config-label" title={labelTitle}>{label}</span>
        <NumberDraftInput
          className="sg-module-config-input"
          value={value === undefined || value === null || value === '' ? null : Number(value)}
          whenEmpty={typeof field.default === 'number' ? field.default : undefined}
          step={field.step}
          min={field.min}
          max={field.max}
          // An emptied field is left out, so the module uses its own default as if it was never filled in.
          onCommit={(v) => onChange(v ?? undefined)}
        />
        {field.unit && <span className="sg-module-config-unit">{field.unit}</span>}
      </label>
    );
  }
  return (
    <label className="sg-module-config-row">
      <span className="sg-module-config-label" title={labelTitle}>{label}</span>
      <input
        type="text"
        className="sg-module-config-input"
        value={String(resolved ?? '')}
        onChange={(e) => onChange(e.target.value)}
      />
      {field.unit && <span className="sg-module-config-unit">{field.unit}</span>}
    </label>
  );
}

// ── Table editor (config field type 'table') ─────────────────────────────────

interface TableEditorProps {
  columns: ModuleConfigTableColumn[];
  rows: Array<Record<string, unknown>>;
  onChange: (rows: Array<Record<string, unknown>>) => void;
  maxHeight?: number;
  model?: WorkbookModel;
  formValues?: Record<string, unknown>;
}

function emptyRow(columns: ModuleConfigTableColumn[]): Record<string, unknown> {
  const row: Record<string, unknown> = {};
  for (const c of columns) {
    // Number cells default to 0, EXCEPT lookup-backed ones (placeholder-driven
    // overrides), which start blank so the computed placeholder shows and the
    // backend uses the computed value until the user types an override.
    row[c.key] = c.type === 'number' && !c.lookup ? 0 : '';
  }
  return row;
}

function cellInput(
  column: ModuleConfigTableColumn,
  cell: unknown,
  onCellChange: (v: unknown) => void,
  selectOptions: ResolvedOption[],
  placeholder?: string,
): React.ReactNode {
  if (column.type === 'select' && (column.options || column.optionsFrom)) {
    return (
      <SearchableSelect
        className="constraints-cell-input"
        value={String(cell ?? '')}
        options={[{ value: '', label: '—' }, ...selectOptions]}
        onChange={(v) => onCellChange(v)}
      />
    );
  }
  if (column.type === 'number') {
    return (
      <input
        type="number"
        className="constraints-cell-input constraints-cell-input--num"
        value={cell === null || cell === undefined ? '' : String(cell)}
        placeholder={placeholder}
        onChange={(e) => onCellChange(e.target.value === '' ? '' : Number(e.target.value))}
      />
    );
  }
  return (
    <input
      type="text"
      className="constraints-cell-input"
      value={cell === null || cell === undefined ? '' : String(cell)}
      placeholder={placeholder}
      onChange={(e) => onCellChange(e.target.value)}
    />
  );
}

function TableEditor({ columns, rows, onChange, maxHeight, model, formValues }: TableEditorProps) {
  const resolvePlugin = usePluginOptionsResolver();
  // Distinct remote sources (server endpoint OR backend-plugin options name) used
  // by 'select' (options) or 'display' (lookup) columns — fetched once each, async.
  // Keyed by `remoteOptionKey` (endpoint for 'server', name for 'plugin').
  const remoteSources = useMemo(() => {
    const map = new Map<string, { kind: 'server' | 'plugin'; key: string; endpoint?: string; name?: string; baseUrlField?: string }>();
    const add = (spec: { source?: string; endpoint?: string; name?: string; baseUrlField?: string } | undefined) => {
      if (!spec || (spec.source !== 'server' && spec.source !== 'plugin')) return;
      const key = remoteOptionKey(spec);
      if (!key) return;
      map.set(key, { kind: spec.source, key, endpoint: spec.endpoint, name: spec.name, baseUrlField: spec.baseUrlField });
    };
    for (const c of columns) {
      if (c.type === 'select') add(c.optionsFrom);
      if (c.type === 'select' && c.optionsFromByColumn) {
        for (const spec of Object.values(c.optionsFromByColumn.cases)) add(spec);
      }
      if (c.type === 'display') add(c.lookup);
    }
    return Array.from(map.values());
  }, [columns]);
  const [serverData, setServerData] = useState<Record<string, Array<Record<string, unknown>>>>({});

  // Refetch when the SOURCE config changes — but not when a client-side option
  // filter field (e.g. the build-year threshold) changes, since that only
  // re-filters the existing rows. Selection / split changes DO refetch.
  const sourceKey = useMemo(() => {
    const filterFields = new Set<string>();
    for (const c of columns) {
      if (c.type !== 'select') continue;
      const f = c.optionsFrom?.filter;
      const arr = Array.isArray(f) ? f : f ? [f] : [];
      for (const ff of arr) if (ff.valueFrom) filterFields.add(ff.valueFrom);
    }
    const sub: Record<string, unknown> = {};
    Object.entries(formValues ?? {}).forEach(([k, v]) => { if (!filterFields.has(k)) sub[k] = v; });
    return JSON.stringify(sub);
  }, [formValues, columns]);

  useEffect(() => {
    if (remoteSources.length === 0) return;
    let cancelled = false;
    const store = (key: string, fetched: Array<Record<string, unknown>>) => {
      if (!cancelled) setServerData((prev) => ({ ...prev, [key]: fetched }));
    };
    remoteSources.forEach((src) => {
      if (src.kind === 'plugin') {
        if (!resolvePlugin) return;
        resolvePlugin(src.name ?? src.endpoint ?? '', formValues ?? {})
          .then((rows) => store(src.key, rows))
          .catch(() => { /* keep prior/empty */ });
        return;
      }
      const baseRaw = src.baseUrlField ? formValues?.[src.baseUrlField] : undefined;
      const base = String(baseRaw || 'http://127.0.0.1:8765').replace(/\/+$/, '');
      fetch(base + (src.endpoint ?? ''), {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ config: formValues ?? {} }),
      })
        .then((r) => (r.ok ? r.json() : null))
        .then((j) => {
          if (cancelled || !j) return;
          store(src.key, Array.isArray(j) ? j : (j.rows || []));
        })
        .catch(() => { /* server down → keep prior/empty */ });
    });
    return () => { cancelled = true; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sourceKey, remoteSources]);

  // Per-column 'select' options (dynamic source wins, static is the fallback).
  const columnOptions = useMemo(() => {
    const map: Record<string, ResolvedOption[]> = {};
    for (const c of columns) {
      if (c.type !== 'select') continue;
      const staticOpts = (c.options ?? []).map((opt) => ({ value: String(opt.value), label: String(opt.label ?? opt.value) }));
      if (c.optionsFrom?.source === 'server' || c.optionsFrom?.source === 'plugin') {
        const dyn = optionsFromRows(c.optionsFrom, serverData[remoteOptionKey(c.optionsFrom)] ?? [], formValues);
        map[c.key] = dyn.length ? dyn : staticOpts;
      } else {
        map[c.key] = resolveStaticOrDynamic(c.optionsFrom, staticOpts, { model, formValues });
      }
    }
    return map;
  }, [columns, model, formValues, serverData]);

  // Per-column server lookup maps (matched key → value), for any column that
  // declares `lookup` — used as read-only text ('display') or as a number/text
  // cell's placeholder (the computed default the user can override).
  const lookupMaps = useMemo(() => {
    const out: Record<string, Record<string, string>> = {};
    for (const c of columns) {
      if (c.lookup?.source !== 'server' && c.lookup?.source !== 'plugin') continue;
      const fetched = serverData[remoteOptionKey(c.lookup)] ?? [];
      const keyCol = c.lookup.keyColumn ?? c.lookup.matchColumn;
      const m: Record<string, string> = {};
      for (const r of fetched) {
        const k = String(r[keyCol] ?? '');
        if (!k) continue;
        const v = r[c.lookup.valueColumn];
        m[k] = v === undefined || v === null ? '' : String(v);
      }
      out[c.key] = m;
    }
    return out;
  }, [columns, serverData]);

  // Per-ROW options for a 'select' cell whose source depends on a sibling
  // column (`optionsFromByColumn`): read this row's switch column, pick the
  // matching case, and resolve it. Falls back to the shared column options.
  const cellOptions = (c: ModuleConfigTableColumn, row: Record<string, unknown>): ResolvedOption[] => {
    const byCol = c.optionsFromByColumn;
    if (byCol) {
      const sw = String(row[byCol.switchColumn] ?? '').trim();
      const spec = sw ? byCol.cases[sw] : undefined;
      if (!spec) return [];
      const staticOpts = (c.options ?? []).map((opt) => ({ value: String(opt.value), label: String(opt.label ?? opt.value) }));
      if (spec.source === 'server' || spec.source === 'plugin') {
        const dyn = optionsFromRows(spec, serverData[remoteOptionKey(spec)] ?? [], formValues);
        return dyn.length ? dyn : staticOpts;
      }
      return resolveStaticOrDynamic(spec, staticOpts, { model, formValues });
    }
    return columnOptions[c.key] ?? [];
  };

  const lookupValue = (c: ModuleConfigTableColumn, row: Record<string, unknown>): string => {
    if (!c.lookup) return '';
    const key = String(row[c.lookup.matchColumn] ?? '');
    return (key && lookupMaps[c.key]?.[key]) || '';
  };

  const updateCell = (rowIdx: number, key: string, val: unknown) => {
    const next = rows.map((r, i) => (i === rowIdx ? { ...r, [key]: val } : r));
    onChange(next);
  };
  const addRow = () => onChange([...rows, emptyRow(columns)]);
  const deleteRow = (rowIdx: number) => {
    const next = rows.filter((_, i) => i !== rowIdx);
    onChange(next);
  };

  return (
    <div className="sg-module-table-editor">
      <div
        className="constraints-table-wrap"
        style={maxHeight !== undefined ? { maxHeight, overflowY: 'auto' } : undefined}
      >
      <table className="constraints-table">
        <thead>
          <tr>
            {columns.map((c) => (
              <th
                key={c.key}
                style={c.width ? { width: typeof c.width === 'number' ? `${c.width}px` : c.width } : undefined}
              >
                {c.label ?? c.key}
              </th>
            ))}
            <th aria-label="actions" />
          </tr>
        </thead>
        <tbody>
          {rows.length === 0 ? (
            <tr>
              <td colSpan={columns.length + 1} className="constraints-cell-placeholder" style={{ textAlign: 'center', padding: '8px 0' }}>
                No rows — click “+ Add row” to start.
              </td>
            </tr>
          ) : (
            rows.map((row, rowIdx) => (
              <tr key={rowIdx}>
                {columns.map((c) => (
                  <td key={c.key}>
                    {c.type === 'display'
                      ? <span className="constraints-cell-display">{lookupValue(c, row) || '—'}</span>
                      : cellInput(
                          c,
                          row[c.key],
                          (v) => updateCell(rowIdx, c.key, v),
                          cellOptions(c, row),
                          c.lookup ? lookupValue(c, row) || undefined : undefined,
                        )}
                  </td>
                ))}
                <td>
                  <button
                    type="button"
                    className="gcc-del"
                    onClick={() => deleteRow(rowIdx)}
                    aria-label={`Delete row ${rowIdx + 1}`}
                  >
                    ×
                  </button>
                </td>
              </tr>
            ))
          )}
        </tbody>
      </table>
      </div>
      <button type="button" className="tb-btn" style={{ marginTop: 8 }} onClick={addRow}>
        + Add row
      </button>
    </div>
  );
}

// ── Module card ───────────────────────────────────────────────────────────────

interface ModuleCardProps {
  module: ModuleDescriptor;
  enabled: boolean;
  eligible: boolean;
  onToggleEnabled: () => void;
  onUninstall: () => void;
}

function ModuleCard({
  module, enabled, eligible, onToggleEnabled, onUninstall,
}: ModuleCardProps) {
  const [expanded, setExpanded] = useState(false);

  return (
    <div className={`sg-module-card${expanded ? ' sg-module-card--open' : ''}`}>
      {/* ── Header (always visible) ─────────────────────────────────── */}
      <button
        type="button"
        className="sg-module-card-header"
        onClick={() => setExpanded((v) => !v)}
        aria-expanded={expanded}
      >
        <div className="sg-module-name-row">
          <strong className="sg-module-name">{module.name || module.id}</strong>
          <span className={`sg-module-status sg-module-status--${module.status}`}>
            {statusLabel(module)}
          </span>
          <span className="sg-module-card-chevron" aria-hidden>{expanded ? '▴' : '▾'}</span>
        </div>
        <p className="sg-module-meta">
          {module.id} · v{module.version || '—'} · sdk {module.sdkVersion || '—'}
        </p>
      </button>

      {/* ── Body (expanded only) ────────────────────────────────────── */}
      {expanded && (
        <div className="sg-module-card-body">
          <p className="sg-module-meta">
            Capabilities: {module.capabilities.length > 0 ? module.capabilities.join(', ') : '—'}
          </p>

          {module.diagnostics.length > 0 && (
            <div className="sg-module-diag-list">
              {module.diagnostics.map((item, i) => (
                <p key={i} className="sg-error-text">{item}</p>
              ))}
            </div>
          )}

          <div className="sg-module-action-row">
            <code className="sg-module-root-path">{module.modulePath}</code>
            <div className="sg-module-action-bottom">
              <div className="sg-module-btn-row">
                <button
                  className={`tb-btn sg-module-toggle-btn${enabled ? '' : ' tb-btn--muted'}`}
                  disabled={!eligible}
                  onClick={onToggleEnabled}
                  title={eligible ? 'Enable for future runs.' : 'Only ready modules can be enabled.'}
                >
                  {enabled ? 'Enabled' : 'Enable'}
                </button>
                <button
                  className="tb-btn tb-btn--muted"
                  onClick={onUninstall}
                  title="Remove this module completely."
                >
                  Uninstall
                </button>
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

// ── Section ───────────────────────────────────────────────────────────────────

export function ModuleManagerSection({
  inventory, loading, error,
  enabledIds, isEnabled, isEnableEligible,
  onToggleEnabled, onInstall, onUninstall,
}: ModuleManagerSectionProps) {
  const fileInputRef = useRef<HTMLInputElement>(null);
  const modules = inventory?.modules ?? [];

  function handleFileChange(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    if (file) { onInstall(file); e.target.value = ''; }
  }

  return (
    <div className="sg-module-rail">
      <div className="sg-module-head">
        <span className="sg-module-meta">
          {inventory
            ? `SDK ${inventory.host.sdkVersion} · ${enabledIds.length} enabled`
            : 'No host'}
        </span>
        <button className="tb-btn" onClick={() => fileInputRef.current?.click()} disabled={loading}>
          {loading ? 'Installing…' : 'Install'}
        </button>
        <input ref={fileInputRef} type="file" accept=".zip,application/zip"
          style={{ display: 'none' }} onChange={handleFileChange} />
      </div>

      {error && <p className="sg-error-text">{error}</p>}

      {modules.length === 0 ? (
        <p className="sg-setting-hint" style={{ marginTop: 8 }}>
          No modules installed yet. Click Install to select a <code>.zip</code> module package.
        </p>
      ) : (
        <div className="sg-module-list">
          {modules.map((module) => (
            <ModuleCard
              key={module.id}
              module={module}
              enabled={isEnabled(module.id) && isEnableEligible(module)}
              eligible={isEnableEligible(module)}
              onToggleEnabled={() => {
                const enabled = isEnabled(module.id) && isEnableEligible(module);
                onToggleEnabled(module.id, !enabled);
              }}
              onUninstall={() => onUninstall(module)}
            />
          ))}
        </div>
      )}
    </div>
  );
}
