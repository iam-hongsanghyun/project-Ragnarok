/**
 * Editor guidance for PyPSA 1.3/1.4 attributes (P46).
 *
 * The generic grid shows every schema column but cannot say that `v_ang_min`
 * is now ignored, that `phase_shift_*` are degrees, or that `start_up_cost`
 * may be a time series. This is the one place that knowledge lives; the table
 * header and the attribute-doc panel read it.
 */

export interface AttributeHint {
  /** Logical group shown as a chip ("Maintenance", "Phase shifter", ...). */
  group?: string;
  /** Unit that overrides the schema's (the schema says "Degrees"/"degrees"). */
  unit?: string;
  /** Marks a deprecated attribute (header gets a `[deprecated]` badge). */
  deprecated?: boolean;
  /** One-sentence guidance shown in the attribute-doc panel. */
  note: string;
}

const MAINTENANCE_SHEETS = new Set(['generators', 'links', 'processes']);
const MAINTENANCE_ATTRS = new Set([
  'maintainable', 'maintenance_duration', 'maintenance_pu', 'maintenance_events',
]);
/** Columns that PyPSA does not have; the app reads them wherever outages are sampled. */
const OUTAGE_HINTS: Record<string, AttributeHint> = {
  forced_outage_rate: { group: 'Forced outages', unit: 'p.u.', note: 'Share of time the unit is out in full, 0 to below 1. Blank = no outage in a chain; a study takes its own rate.' },
  mean_time_to_repair: { group: 'Forced outages', unit: 'h', note: 'Mean length of a full outage. A chain needs it with forced_outage_rate; a study takes its own.' },
  partial_outage_rate: { group: 'Forced outages', unit: 'p.u.', note: 'Share of time the unit is partly out. Below 1 together with forced_outage_rate. Blank or 0 = never.' },
  partial_outage_capacity_pu: { group: 'Forced outages', unit: 'p.u.', note: 'Share of the capacity that is left during a partial outage, above 0 and below 1.' },
  partial_outage_repair_hours: { group: 'Forced outages', unit: 'h', note: 'Mean length of a partial outage. Blank = mean_time_to_repair.' },
};
const ANGLE_SHEETS = new Set(['lines', 'transformers']);
const TS_COST_ATTRS = new Set(['start_up_cost', 'shut_down_cost']);

export function getAttributeHint(sheet: string, attribute: string): AttributeHint | null {
  if (MAINTENANCE_SHEETS.has(sheet) && MAINTENANCE_ATTRS.has(attribute)) {
    const unit = attribute === 'maintenance_duration' ? 'h' : attribute === 'maintenance_pu' ? 'p.u.' : undefined;
    return {
      group: 'Maintenance',
      unit,
      note:
        'Scheduled maintenance (PyPSA 1.3+): set maintainable = true and the solver places '
        + '`maintenance_events` outages of `maintenance_duration` hours, each derating capacity by '
        + '`maintenance_pu`. Adds binary variables (a MILP) - Force-LP relaxes it.',
    };
  }
  if ((sheet === 'generators' || sheet === 'links') && Object.hasOwn(OUTAGE_HINTS, attribute)) return OUTAGE_HINTS[attribute];
  if (sheet === 'transformers' && (attribute === 'phase_shift_min' || attribute === 'phase_shift_max')) {
    return {
      group: 'Phase shifter',
      unit: 'deg',
      note:
        'Bounds of an optimised phase-shifting transformer. When min < max the shift is a per-snapshot '
        + 'decision variable and the `phase_shift` setpoint is ignored; min = max fixes it.',
    };
  }
  if (sheet === 'transformers' && attribute === 'phase_shift') {
    return {
      group: 'Phase shifter',
      unit: 'deg',
      note: 'Fixed phase-shift setpoint (can be a time series). Ignored when phase_shift_min < phase_shift_max.',
    };
  }
  if (ANGLE_SHEETS.has(sheet) && attribute === 'v_ang_max') {
    return {
      unit: 'deg',
      note:
        'Enforced in PyPSA 1.4 as a symmetric cap on |angle difference| across the branch '
        + '(for transformers including the phase shift). inf = no limit.',
    };
  }
  if (ANGLE_SHEETS.has(sheet) && attribute === 'v_ang_min') {
    return {
      deprecated: true,
      unit: 'deg',
      note:
        'Deprecated and ignored since PyPSA 1.4 - a finite value is warned about and dropped before the '
        + 'solve. Use v_ang_max (symmetric).',
    };
  }
  if (MAINTENANCE_SHEETS.has(sheet) && TS_COST_ATTRS.has(attribute)) {
    return {
      note:
        `Can be a time series: add a \`${sheet}-${attribute}\` sheet (one column per component) to price `
        + 'each start/stop by snapshot. Only applies to committable units.',
    };
  }
  if (sheet === 'carriers' && attribute === 'renewable') {
    return {
      note:
        'Whether generation of this carrier counts as renewable (true or false; leave blank for Not classified). '
        + 'Never guessed from co2_emissions or the carrier name.',
    };
  }
  if (sheet === 'carriers' && attribute === 'electricity') {
    return {
      note:
        'Whether buses of this carrier belong to the electric system in the results: dispatch mix, demand and prices '
        + '(true or false). Blank: by name (AC, DC, electricity, elec, power or no carrier).',
    };
  }
  if (sheet === 'buses' && attribute === 'load_shedding') {
    return {
      note:
        'Whether load may be shed at this bus when load shedding is on (true or false). '
        + 'Blank: yes, but for a water bus (unit m3).',
    };
  }
  if (sheet === 'buses' && attribute === 'load_shedding_cost') {
    return { note: 'Value of lost load at this bus (currency/MWh). Blank: the cost in the run settings.' };
  }
  if (sheet === 'carriers' && (attribute === 'max_growth' || attribute === 'max_relative_growth')) {
    return {
      group: 'Growth limit',
      unit: attribute === 'max_growth' ? 'MW' : 'ratio',
      note:
        'Caps NEW capacity per investment period (max_growth in MW; max_relative_growth as a ratio of the '
        + 'previous period). Binds only in multi-period (pathway) runs. Edit all carriers together in '
        + 'Market > Policy > Constraints > Standard Constraints.',
    };
  }
  return null;
}

/**
 * Pull columns that share a hint group next to each other (at the position of the
 * group's first column), so e.g. the four maintenance fields read as one block even
 * when the schema or an imported file scatters them. Stable; ungrouped columns and
 * the frozen first column keep their order.
 */
export function groupColumns(sheet: string, cols: string[]): string[] {
  const byGroup = new Map<string, string[]>();
  for (const c of cols) {
    const g = getAttributeHint(sheet, c)?.group;
    if (g) byGroup.set(g, [...(byGroup.get(g) ?? []), c]);
  }
  if (byGroup.size === 0) return cols;
  const out: string[] = [];
  const placed = new Set<string>();
  for (const c of cols) {
    if (placed.has(c)) continue;
    const g = getAttributeHint(sheet, c)?.group;
    for (const member of g ? byGroup.get(g)! : [c]) {
      out.push(member);
      placed.add(member);
    }
  }
  return out;
}

/** Header label: `name (unit) *`, with the deprecated badge and the hint's unit applied. */
export function decorateHeader(
  sheet: string,
  col: string,
  schemaUnit: string | undefined,
  required: boolean,
): string {
  const hint = getAttributeHint(sheet, col);
  const rawUnit = hint?.unit ?? (schemaUnit && schemaUnit !== 'n/a' ? schemaUnit : '');
  const unit = rawUnit ? ` (${rawUnit})` : '';
  return `${col}${unit}${required ? ' *' : ''}${hint?.deprecated ? ' [deprecated]' : ''}`;
}
