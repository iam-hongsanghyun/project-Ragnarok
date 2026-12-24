/** The Power-to-X part tells the composite form how its technology data is read, so the form shows it wherever it opens. */
import { expect, it } from '@jest/globals';
import { fetchP2XTechnologies } from 'app/composites/api';
import { stubFetch } from 'app/testing/dom';
import './menu';

it('registers its technology data with the composites', async () => {
  const asked: string[] = [];
  stubFetch((url) => { asked.push(url); return { json: { technologies: { aec: { label: 'Alkaline', parameters: {} } } } }; });
  expect((await fetchP2XTechnologies()).technologies.aec.label).toBe('Alkaline');
  expect(asked).toEqual([expect.stringMatching(/\/api\/p2x\/technologies$/)]);
});
