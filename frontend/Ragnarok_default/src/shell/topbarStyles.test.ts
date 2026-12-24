/** The narrow-window rules of the top bar only work below the rules they change: equal selectors, the later one wins. */
import { expect, it } from '@jest/globals';
import fs from 'fs';
import path from 'path';

const css = fs.readFileSync(path.resolve(process.cwd(), 'src/index.css'), 'utf8').replace(/\r/g, '');
const narrow = css.slice(css.indexOf('/* The top bar in a narrow window'));

it.each(['.topbar', '.topbar-right', '.topbar-status', '.topbar-brand-name', '.nav-entry', '.nav-entry-view', '.tour-button-short'])(
  'the narrow rule of %s comes after its plain rule', (selector) => {
    expect(narrow).toContain(`\n  ${selector} {`);
    const plain = css.split('\n').reduce((last, line, i) => (line === `${selector} {` || line.startsWith(`${selector} { `) ? i : last), 0);
    expect(plain).toBeLessThan(css.slice(0, css.length - narrow.length).split('\n').length);
  });

it('the right side can go to a second row instead of covering the areas', () => {
  const rule = (selector: string) => css.slice(css.indexOf(`\n${selector} {`)).split('}')[0];
  expect(rule('.topbar')).toContain('flex-wrap: wrap');
  expect(rule('.topbar-right')).toContain('flex: 1 1 auto');
});
