/** What a typed or pasted text becomes in a cell of the table, and what to say when it is not taken. */
import type { Primitive } from 'app/types';

/**
 * The stored value of `raw` typed over `current`. An empty text empties the cell. A cell that holds a number takes a number
 * only: any other text leaves it as it was, and `refusedText` says so.
 */
export function inferInputValue(raw: string, current: Primitive): Primitive {
  if (raw.trim() === '') return '';
  if (typeof current === 'number') {
    const parsed = Number(raw);
    return Number.isFinite(parsed) ? parsed : current;
  }
  if (typeof current === 'boolean') return raw.toLowerCase() === 'true';
  if (raw.toLowerCase() === 'true') return true;
  if (raw.toLowerCase() === 'false') return false;
  const parsed = Number(raw);
  if (Number.isFinite(parsed) && /^-?\d+(\.\d+)?$/.test(raw.trim())) return parsed;
  return raw;
}

/** One cell edit: the text and the value of before and after. */
export interface CellEdit { col: string; raw: string; current: Primitive; value: Primitive }

/** The sentence for texts a number cell did not take, or '' when all were taken. */
export function refusedText(edits: CellEdit[]): string {
  const refused = edits.filter((e) => typeof e.current === 'number' && e.value === e.current && e.raw.trim() !== '' && !Number.isFinite(Number(e.raw)));
  if (refused.length === 0) return '';
  const [first] = refused;
  const more = refused.length > 1 ? ` ${refused.length - 1} more cell(s) kept their number for the same reason.` : '';
  return `"${first.raw}" is not a number, so ${first.col} stays ${first.current}.${more}`;
}
