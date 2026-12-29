/**
 * Parse the human-friendly constraint code box into a structured JSON spec
 * (the wire format the frontend sends to the backend). Mirrors the backend
 * parser in backend/market/policy/constraints/constraint_dsl.py — keep the two in sync.
 *
 * Grammar (one constraint per line; `#` comments; blank lines ignored):
 *   line     := linexpr ("<="|">="|"==") linexpr
 *   linexpr  := term (("+"|"-") term)*
 *   term     := [NUMBER "*"] atom
 *   atom     := ("gen"|"cap"|"cf"|"emissions") ["(" selector ")"] | "load_shed"
 *             | COMPONENT "." ATTRIBUTE ["(" selector ")"] | NUMBER
 *   selector := VALUE ("&" VALUE)*               // carrier ∈ {values}
 *             | COLUMN "," VALUE ("&" VALUE)*    // generator column ∈ {values}
 *             | COLUMN "=" VALUE ("|" VALUE)* ("&" COLUMN "=" VALUE ("|" VALUE)*)*   // every condition holds
 */
import { ConstraintSpec, ConstraintTerm, ConstraintTermKind } from 'app/types';

/** A term as the text states it: what the shared type has, several conditions, and a variable or input of any component. */
export interface StatedTerm extends ConstraintTerm {
  /** Conditions that must all hold, e.g. gen(carrier=solar & region=north). */
  where?: { column: string; values: string[] }[];
  /** Kind 'of', e.g. link.p. */
  component?: string;
  attribute?: string;
}

const FUNC_ATOMS = new Set(['gen', 'cap', 'cf', 'emissions']);
const BARE_ATOMS = new Set(['gen', 'cap', 'emissions', 'load_shed']);
const SENSES = new Set(['<=', '>=', '==']);

export interface ParsedConstraintLine {
  spec?: ConstraintSpec;
  lineNo: number;
  raw: string;
  error?: string;
}

type Token = { kind: string; val: string };

const TOKEN_RE = /\s*(<=|>=|==|\d+(?:\.\d+)?(?:[eE][+-]?\d+)?|"[^"]*"|[A-Za-z_][A-Za-z0-9_]*|\(|\)|\*|\+|-|,|&|\||=|\.)/y;

function tokenize(s: string): Token[] | string {
  const tokens: Token[] = [];
  let pos = 0;
  while (pos < s.length) {
    if (/\s/.test(s[pos])) { pos += 1; continue; }
    TOKEN_RE.lastIndex = pos;
    const m = TOKEN_RE.exec(s);
    if (!m || m.index !== pos) return `unexpected character '${s[pos]}'`;
    const raw = m[1];
    let kind: string;
    if (raw === '<=' || raw === '>=' || raw === '==') kind = 'op';
    else if (/^[0-9]/.test(raw)) kind = 'num';
    else if (raw.startsWith('"')) kind = 'str';
    else if (/^[A-Za-z_]/.test(raw)) kind = 'ident';
    else kind = { '(': 'lparen', ')': 'rparen', '*': 'star', '+': 'plus', '-': 'minus', ',': 'comma', '&': 'amp', '|': 'bar', '=': 'eq', '.': 'dot' }[raw] ?? 'op';
    tokens.push({ kind, val: raw });
    pos += m[0].length;
  }
  return tokens;
}

function parseLinexpr(tokens: Token[]): StatedTerm[] | string {
  const terms: StatedTerm[] = [];
  let i = 0;
  let sign = 1;
  const n = tokens.length;
  if (n === 0) return 'empty expression';
  /** Read one selector value at the cursor and advance past it. Declared once
   *  here rather than per-iteration: the cursor `i` is shared parser state, and
   *  a closure over it re-created inside the loop trips `no-loop-func`. */
  const readValue = (): string | null => {
    if (i >= n || (tokens[i].kind !== 'ident' && tokens[i].kind !== 'str')) return null;
    const v = tokens[i].val.replace(/^"|"$/g, '');
    i += 1;
    return v;
  };
  while (i < n) {
    let coef = sign;
    if (tokens[i].kind === 'num' && i + 1 < n && tokens[i + 1].kind === 'star') {
      coef = sign * parseFloat(tokens[i].val);
      i += 2;
      // `2 *` with nothing after it ran off the end: without this guard the
      // `tokens[i]` below is undefined and reading `.kind` throws, surfacing as
      // a crash rather than a parse error in the constraint editor.
      if (i >= n) return `expected a term after '${tokens[i - 2].val} *'`;
    }
    const tok = tokens[i];
    if (tok.kind === 'num') {
      terms.push({ coef: coef * parseFloat(tok.val), kind: 'const' });
      i += 1;
    } else if (tok.kind === 'ident') {
      const name = tok.val;
      i += 1;
      let carrier: string | undefined;
      let column: string | undefined;
      let values: string[] | undefined;
      let where: { column: string; values: string[] }[] | undefined;
      let attribute: string | undefined;
      if (i < n && tokens[i].kind === 'dot') {
        i += 1; // .
        if (i >= n || tokens[i].kind !== 'ident') return `expected an attribute after '${name}.'`;
        attribute = tokens[i].val;
        i += 1;
      }
      const hasParen = i < n && tokens[i].kind === 'lparen';
      if (hasParen) {
        i += 1; // (
        const first = readValue();
        if (first === null) return `expected carrier or column name in '${name}(...)'`;
        if (i < n && tokens[i].kind === 'comma') {
          i += 1; // ,
          column = first;
          const v = readValue();
          if (v === null) return `expected value in '${name}(...)'`;
          values = [v];
        } else if (i < n && tokens[i].kind === 'eq') {
          where = [];
          let col = first;
          for (;;) {
            if (i >= n || tokens[i].kind !== 'eq') return `expected '=' after '${col}' in '${name}(...)'`;
            const anyOf: string[] = [];
            do {
              i += 1; // = or |
              const v = readValue();
              if (v === null) return `expected value in '${name}(...)'`;
              anyOf.push(v);
            } while (i < n && tokens[i].kind === 'bar');
            where.push({ column: col, values: anyOf });
            if (i >= n || tokens[i].kind !== 'amp') break;
            i += 1; // &
            const next = readValue();
            if (next === null) return `expected column name in '${name}(...)'`;
            col = next;
          }
        } else if (i < n && tokens[i].kind === 'amp') {
          values = [first];
        } else {
          carrier = first;
        }
        while (values !== undefined && i < n && tokens[i].kind === 'amp') {
          i += 1; // &
          const v = readValue();
          if (v === null) return `expected value in '${name}(...)'`;
          values.push(v);
        }
        if (i >= n || tokens[i].kind !== 'rparen') return `missing ')' in '${name}(...)'`;
        i += 1;
      }
      if (attribute !== undefined) {
        const term: StatedTerm = { coef, kind: 'of', component: name, attribute };
        if (carrier !== undefined) term.carrier = carrier;
        if (column !== undefined) term.column = column;
        if (values !== undefined) term.values = values;
        if (where !== undefined) term.where = where;
        terms.push(term);
      } else if (hasParen) {
        if (!FUNC_ATOMS.has(name)) return `'${name}(...)' is not a valid term`;
        const term: StatedTerm = { coef, kind: name as ConstraintTermKind };
        if (carrier !== undefined) term.carrier = carrier;
        if (column !== undefined) term.column = column;
        if (values !== undefined) term.values = values;
        if (where !== undefined) term.where = where;
        terms.push(term);
      } else {
        if (!BARE_ATOMS.has(name)) return `unknown term '${name}'`;
        terms.push({ coef, kind: name as ConstraintTermKind });
      }
    } else {
      return `unexpected token '${tok.val}'`;
    }
    if (i < n) {
      if (tokens[i].kind === 'plus') { sign = 1; i += 1; }
      else if (tokens[i].kind === 'minus') { sign = -1; i += 1; }
      else return `expected '+' or '-' before '${tokens[i].val}'`;
      if (i >= n) return 'expression ends with an operator';
    }
  }
  return terms;
}

function parseLine(raw: string, lineNo: number): ParsedConstraintLine {
  const toks = tokenize(raw);
  if (typeof toks === 'string') return { lineNo, raw, error: toks };
  const opIdx = toks.map((t, idx) => (t.kind === 'op' ? idx : -1)).filter((x) => x >= 0);
  if (opIdx.length === 0) return { lineNo, raw, error: 'missing comparator (one of <=, >=, ==)' };
  if (opIdx.length > 1) return { lineNo, raw, error: 'only one comparator allowed per line' };
  const sense = toks[opIdx[0]].val;
  if (!SENSES.has(sense)) return { lineNo, raw, error: 'invalid comparator' };
  const lhs = parseLinexpr(toks.slice(0, opIdx[0]));
  if (typeof lhs === 'string') return { lineNo, raw, error: lhs };
  const rhs = parseLinexpr(toks.slice(opIdx[0] + 1));
  if (typeof rhs === 'string') return { lineNo, raw, error: rhs };
  return { lineNo, raw, spec: { id: raw.trim(), lhs, sense: sense as ConstraintSpec['sense'], rhs } };
}

/** Parse the whole code box; returns per-line results (spec or error). */
export function parseConstraintDsl(text: string): ParsedConstraintLine[] {
  const out: ParsedConstraintLine[] = [];
  text.split(/\r?\n/).forEach((rawLine, idx) => {
    const line = rawLine.split('#', 1)[0].trim();
    if (!line) return;
    out.push(parseLine(line, idx + 1));
  });
  return out;
}

/** Why a run with this text must not start, or null: a line left out would loosen the problem without a word. */
export function dslRunProblem(text: string): string | null {
  const wrong = parseConstraintDsl(text).filter((line) => line.error);
  if (wrong.length === 0) return null;
  return `Run blocked - ${wrong.length} custom-constraint line(s) cannot be read `
    + `(${wrong.map((line) => `line ${line.lineNo}: ${line.error}`).join('; ')}). `
    + 'Fix or delete them in Market → Policy → Constraints → Advanced Constraints.';
}

/** Convenience: just the valid specs (drops lines with parse errors). */
export function dslToSpecs(text: string): ConstraintSpec[] {
  return parseConstraintDsl(text)
    .map((r) => r.spec)
    .filter((s): s is ConstraintSpec => !!s);
}
