import { describe, it, expect } from '@jest/globals';
import { dslRunProblem, dslToSpecs, parseConstraintDsl } from './dsl';

describe('constraintDsl parser (mirrors backend)', () => {
  it('a line that cannot be read stops the run, and is named', () => {
    expect(dslRunProblem('gen(coal) <= 1000\n# a note\n')).toBeNull();
    expect(dslRunProblem('gen(coal) <= 1000\ngen(gas)')).toContain('line 2: missing comparator');
  });

  it('parses a carrier cap into a structured spec', () => {
    const specs = dslToSpecs('gen(coal) <= 1000');
    expect(specs).toHaveLength(1);
    expect(specs[0].lhs).toEqual([{ coef: 1, kind: 'gen', carrier: 'coal' }]);
    expect(specs[0].sense).toBe('<=');
    expect(specs[0].rhs).toEqual([{ coef: 1000, kind: 'const' }]);
  });

  it('parses signed multi-term and bare/cf atoms', () => {
    const [s] = dslToSpecs('gen(solar) + gen(wind) - 2*gen(gas) >= 5000');
    expect(s.lhs).toEqual([
      { coef: 1, kind: 'gen', carrier: 'solar' },
      { coef: 1, kind: 'gen', carrier: 'wind' },
      { coef: -2, kind: 'gen', carrier: 'gas' },
    ]);
    expect(dslToSpecs('cf(nuclear) <= 0.8')[0].lhs[0]).toEqual({ coef: 1, kind: 'cf', carrier: 'nuclear' });
    expect(dslToSpecs('load_shed <= 100')[0].lhs[0]).toEqual({ coef: 1, kind: 'load_shed' });
    expect(dslToSpecs('emissions <= 0.5 * gen')[0].rhs[0]).toEqual({ coef: 0.5, kind: 'gen' });
  });

  it('parses multi-value and column selectors', () => {
    expect(dslToSpecs('gen(solar & wind) <= 5000')[0].lhs).toEqual([
      { coef: 1, kind: 'gen', values: ['solar', 'wind'] },
    ]);
    expect(dslToSpecs('cap(type, solar & wind) <= 100000')[0].lhs).toEqual([
      { coef: 1, kind: 'cap', column: 'type', values: ['solar', 'wind'] },
    ]);
    expect(dslToSpecs('cf("fuel group", vre & "run of river") <= 0.8')[0].lhs).toEqual([
      { coef: 1, kind: 'cf', column: 'fuel group', values: ['vre', 'run of river'] },
    ]);
    // single-carrier form stays on the legacy wire shape
    expect(dslToSpecs('cap(solar) <= 80')[0].lhs).toEqual([{ coef: 1, kind: 'cap', carrier: 'solar' }]);
  });

  it('reports a dangling coefficient instead of throwing', () => {
    // `NUMBER *` at the end of an expression used to run the cursor past the
    // last token, so the parser threw a TypeError out of the editor.
    expect(() => parseConstraintDsl('gen(a) <= 2 *')).not.toThrow();
    expect(parseConstraintDsl('gen(a) <= 2 *')[0].error).toMatch(/expected a term after/);
    expect(parseConstraintDsl('2 * <= 1')[0].error).toMatch(/expected a term after/);
  });

  it('rejects malformed selectors', () => {
    expect(parseConstraintDsl('gen(type,) <= 1')[0].error).toMatch(/expected value/);
    expect(parseConstraintDsl('gen(solar &) <= 1')[0].error).toMatch(/expected value/);
    expect(parseConstraintDsl('gen(type, a, b) <= 1')[0].error).toMatch(/missing '\)'/);
    expect(parseConstraintDsl('load_shed(x) <= 1')[0].error).toMatch(/not a valid term/);
  });

  it('reads a term on any component, and conditions that all have to hold', () => {
    expect(dslToSpecs('link.p(carrier=dc|ac & region=north) <= 0.5 * load.p_set')[0]).toMatchObject({
      lhs: [{ coef: 1, kind: 'of', component: 'link', attribute: 'p', where: [{ column: 'carrier', values: ['dc', 'ac'] }, { column: 'region', values: ['north'] }] }],
      rhs: [{ coef: 0.5, kind: 'of', component: 'load', attribute: 'p_set' }],
    });
    expect(dslToSpecs('gen(carrier=solar & region=north) <= 1')[0].lhs[0]).toMatchObject({ kind: 'gen', where: [{ column: 'carrier', values: ['solar'] }, { column: 'region', values: ['north'] }] });
  });

  it('skips comments/blank lines and reports errors per line', () => {
    expect(dslToSpecs('gen(coal) <= 1000\n# comment\n\nload_shed <= 5')).toHaveLength(2);
    const results = parseConstraintDsl('gen(coal) 1000\nfoo(x) <= 1');
    expect(results[0].error).toMatch(/comparator/);
    expect(results[1].error).toMatch(/not a valid term/);
  });
});
