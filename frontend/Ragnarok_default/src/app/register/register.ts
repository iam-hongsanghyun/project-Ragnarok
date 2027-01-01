/**
 * The table by which the functions of the screen reach each other (docs/screen-register.md).
 *
 * A function states what others may take of it in the `offers.ts` of its folder. They take it by name, `use('<function>.<what>')`, and a place that
 * shows what many functions have asks for all of a kind, `allOf('resultCards')`. No file imports another function's folder.
 */
import type { Kinds } from './kinds';
import type { OFFERS } from './generated';

type Offers = typeof OFFERS;
/** Every name of the table. */
export type Name = { [U in keyof Offers & string]: `${U}.${Exclude<keyof Offers[U] & string, keyof Kinds>}` }[keyof Offers & string];
/** What stands behind a name, with its type: `ReturnType<Offered<'queue.useRunSubmit'>>`. */
export type Offered<N extends Name> = N extends `${infer U extends keyof Offers & string}.${infer W}` ? (W extends keyof Offers[U] ? Offers[U][W] : never) : never;

type Loaded = Record<string, unknown>;
type Call = (this: unknown, ...args: unknown[]) => unknown;

/** How the offers are found: the generated list in the app, one file at a time in a test (`setupTests.ts`). */
export interface Source { units: () => readonly string[]; load: (unit: string) => Loaded | undefined }
let source: Source = { units: () => [], load: () => undefined };
export const setSource = (next: Source): void => { source = next; };

function found(name: string): unknown {
  const [unit, what] = name.split('.');
  return source.load(unit)?.[what];
}

/** Whether the function is there, for a caller that can do without it. Not while files load: call it where it is needed. */
export const has = (name: Name): boolean => found(name) !== undefined;

const calls = new Map<string, Call>();

/**
 * A function, hook or component of another function. It is looked up when it is called, so the line may stand at the top of a file.
 *
 * Of a function that is not installed a component draws nothing; anything else says so, unless the caller asked `has` first.
 */
export function use<N extends Name>(name: N): Offered<N> {
  let call = calls.get(name);
  if (!call) {
    const component = /\.[A-Z]/.test(name);
    call = function taken(...args) {
      const real = found(name) as Call | undefined;
      if (real) return real.apply(this, args);
      if (component) return null;
      throw new Error(`${name} is not part of this installation.`);
    };
    calls.set(name, call);
  }
  return call as Offered<N>;
}

type Hook<N extends Name> = Offered<N> extends (...args: infer A) => infer R ? (...args: A) => R extends object ? Partial<R> : R : never;
const NOTHING = {};
/** A hook of a function that the app can do without: without the function it gives an object with nothing in it. */
export function optional<N extends Name>(name: N): Hook<N> {
  const taken = use(name) as Call;
  return ((...args: unknown[]) => (has(name) ? taken(...args) : NOTHING)) as Hook<N>;
}

/** Everything the functions state of one kind. Where the order is seen, the kind has a field for it. */
export function allOf<K extends keyof Kinds>(kind: K): Kinds[K][] {
  return source.units().flatMap((unit) => (source.load(unit)?.[kind] as Kinds[K][] | undefined) ?? []);
}
