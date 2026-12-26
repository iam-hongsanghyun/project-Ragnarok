/** NumberDraftInput: empty is "not set" and never 0, and a text that is not taken is said on the screen. */
import React, { act, useState } from 'react';
import { afterEach, describe, expect, it } from '@jest/globals';
import { mount, setValue, type Mounted } from 'app/testing/dom';
import { NumberDraftInput } from './NumberDraftInput';

let mounted: Mounted | null = null;
afterEach(async () => { await mounted?.unmount(); mounted = null; });

const show = async (start: number | null, props: Partial<React.ComponentProps<typeof NumberDraftInput>> = {}) => {
  const got: (number | null)[] = [];
  function Host() {
    const [value, set] = useState<number | null>(start);
    return <NumberDraftInput {...props} value={value} onCommit={(v) => { got.push(v); set(v); }} />;
  }
  mounted = await mount(<Host />);
  const field = mounted.container.querySelector('input') as HTMLInputElement;
  await act(async () => { field.dispatchEvent(new FocusEvent('focusin', { bubbles: true })); });
  const note = () => mounted?.container.querySelector('[role="alert"]')?.textContent ?? '';
  const blur = async () => { await act(async () => { field.dispatchEvent(new FocusEvent('focusout', { bubbles: true })); }); };
  return { field, got, note, blur };
};

describe('NumberDraftInput', () => {
  it('commits null when it is cleared, stays empty and shows the default in grey', async () => {
    const { field, got, blur } = await show(7, { whenEmpty: 5 });
    await setValue(field, '');
    await blur();
    expect(got).toEqual([null]);
    expect([field.value, field.placeholder]).toEqual(['', '5']);
  });

  it('keeps a typed 0 apart from empty', async () => {
    const { field, got } = await show(null);
    await setValue(field, '0');
    expect(got).toEqual([0]);
  });

  it('stores a share for a field shown in percent', async () => {
    const { field, got } = await show(0.07, { scale: 100, whenEmpty: 0.05 });
    expect([field.value, field.placeholder]).toEqual(['7', '5']);
    await setValue(field, '12.5');
    expect(got).toEqual([0.125]);
  });

  it('says so when a number is moved to the limit', async () => {
    const { field, got, note, blur } = await show(1, { min: 0, max: 10 });
    await setValue(field, '12');
    await blur();
    expect(got).toEqual([10]);
    expect(note()).toBe('12 became 10: the most allowed.');
  });

  it('says so when the text is not a number and keeps the value', async () => {
    const { field, got, note, blur } = await show(3);
    // A browser gives '' for such a text and sets badInput; jsdom has no way to type it.
    Object.defineProperty(field, 'validity', { value: { badInput: true } });
    await blur();
    expect(got).toEqual([]);
    expect(note()).toBe('Not a number, so 3 is kept.');
    expect(field.value).toBe('3');
  });
});
