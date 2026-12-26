/**
 * The one-off cost-basis migration notice (workbook schema 1 -> 2, and fom_cost per year at 4 -> 5).
 *
 * Ragnarok's core hands cost columns to PyPSA unchanged: `capital_cost` is PyPSA's periodised cost per
 * modelled horizon and `overnight_cost` is annuitised by PyPSA itself. An older Ragnarok workbook held an
 * OVERNIGHT price in `capital_cost`, so the server moves it to `overnight_cost` once, when the workbook is
 * loaded. This turns the server's report into the text shown to the user.
 */
import type { CostBasisMigration } from 'app/session/api/session';

function money(v: number): string {
  return Math.round(v).toLocaleString('en-US');
}

function pushReview(lines: string[], review: CostBasisMigration['review']): void {
  if (review.length === 0) return;
  lines.push('Needs your review:');
  review.forEach((r) => lines.push(`  ${r.sheet} / ${r.name}: ${r.reason}`));
}

/** Human-readable summary of a migration report: what moved, at which rate, and what needs a look. */
export function formatCostBasisMigration(m: CostBasisMigration): string {
  const n = m.changedRows.length;
  const lines: string[] = [];
  const budgets = m.budgets ?? [];
  if (budgets.length > 0) {
    lines.push(
      `${budgets.length} energy budget(s) (e_sum) were yearly values that Ragnarok used to scale to the run. PyPSA's e_sum is a total over the `
      + 'modelled horizon, so they moved to the annual-budgets sheet (RAGNAROK_AnnualBudgets) and the module now writes annual x hours / 8760 into e_sum:',
    );
    budgets.forEach((b) => lines.push(`  ${b.component} / ${b.name} / ${b.attribute}: ${money(b.annual)} per year`));
  }
  const fixed = m.fixedCosts ?? [];
  if (fixed.length > 0) {
    lines.push(`fom_cost is money per MW and year. ${fixed.length} value(s) that a builder had written for the modelled horizon are now per year; the solve is unchanged:`);
    fixed.forEach((r) => lines.push(`  ${r.sheet} / ${r.name}: ${money(r.perYear)} per year (was ${money(r.was)})`));
  }
  // A workbook that already held PyPSA's costs (schema 2 and later) says nothing about capital_cost.
  if (n === 0 && (budgets.length > 0 || m.fromVersion >= 2)) {
    pushReview(lines, m.review);
    m.notes.forEach((note) => lines.push(note));
    return lines.join('\n');
  }
  lines.push(
    `This workbook was saved before Ragnarok handed costs to PyPSA unchanged. ${n} row(s) carried an overnight price `
    + 'in capital_cost, which PyPSA would now read as a per-horizon cost. They were moved once to PyPSA\'s '
    + 'overnight_cost (capital_cost set to 0), so the solve is unchanged: PyPSA annuitises overnight_cost '
    + 'with the row\'s discount_rate and lifetime and scales it by the modelled horizon.',
  );
  if (m.discountRate != null) {
    lines.push(`discount_rate written: ${(m.discountRate * 100).toFixed(2)} % (from ${m.discountRateSource || 'the project'}).`);
  }
  m.changedRows.forEach((r) => {
    const life = r.lifetimeDefaulted ? `${r.lifetime} y (was unset)` : r.lifetime != null ? `${r.lifetime} y` : 'not set';
    lines.push(`  ${r.sheet} / ${r.name}: overnight_cost ${money(r.overnight_cost)}, lifetime ${life}${r.extendable ? '' : ', fixed asset (reported, not optimised)'}`);
  });
  pushReview(lines, m.review);
  m.notes.forEach((note) => lines.push(note));
  return lines.join('\n');
}
