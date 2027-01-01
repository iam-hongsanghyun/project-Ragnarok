import { useCallback, useRef, useState } from 'react';
import { getRunChoices } from './api/runChoices';
import { GRID, rowOfPage, type OpenPage, type RunChoiceList, type RunStart } from './logic/runChoice';

export type RunBoxPage = 'choice' | 'conditions';

/**
 * The run box: first what the run solves, then its conditions. Everything set in it is a draft. Nothing of the project changes until
 * `start` hands it on, so closing the box leaves the project as it was.
 */
export function useRunBox({ sync, openPage, functionOfItem, saved }: {
  /** Put the model and the settings as they are on the screen into the project, which the list is made from. */
  sync: () => Promise<void>;
  /** The page that is open now. */
  openPage: () => OpenPage | null;
  functionOfItem: (item: string) => string | undefined;
  /** The switches of the conditions as they are saved. */
  saved: { forceLp: boolean; dryRun: boolean };
}) {
  const [open, setOpen] = useState(false);
  const [page, setPage] = useState<RunBoxPage>('choice');
  const [list, setList] = useState<RunChoiceList | null>(null);
  /** What was pressed and is not answered yet. */
  const [asked, setAsked] = useState<{ solve: string; with: string[] } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [forceLp, setForceLp] = useState(saved.forceLp);
  const [dryRun, setDryRun] = useState(saved.dryRun);
  const turn = useRef(0);
  const isOpen = useRef(false);
  const now = useRef({ sync, openPage, functionOfItem, saved });
  now.current = { sync, openPage, functionOfItem, saved };

  /** Run `read`; an answer that a later press or a closed box has overtaken is dropped. */
  const load = useCallback(async (read: () => Promise<RunChoiceList>) => {
    turn.current += 1;
    const mine = turn.current;
    setError(null);
    try {
      const next = await read();
      if (mine !== turn.current) return;
      setList(next);
      setAsked(null);
    } catch (e) {
      if (mine !== turn.current) return;
      setAsked(null);
      setError(e instanceof Error ? e.message : 'The list of run choices could not be read.');
    }
  }, []);

  const choose = useCallback((solve: string, chosen: string[]) => {
    setAsked({ solve, with: chosen });
    void load(() => getRunChoices(solve, chosen));
  }, [load]);
  const shown = asked ?? (list ? { solve: list.solve, with: list.with } : null);
  const row = list?.what.find((r) => r.id === shown?.solve) ?? null;
  /** The ways and additions that were on last: a choice that takes none, and then another, does not lose them. */
  const kept = useRef<string[]>([]);
  if (shown && row && row.way !== 'companies') kept.current = shown.with;
  const chooseWhat = (id: string) => choose(id, kept.current);
  const toggle = (id: string) => {
    if (shown) choose(shown.solve, shown.with.includes(id) ? shown.with.filter((c) => c !== id) : [...shown.with, id]);
  };

  /** Open the box on `at`; on a box that is open already, only go to that page. */
  const openBox = useCallback(({ at = 'choice', dryRun: dry }: { at?: RunBoxPage; dryRun?: boolean } = {}) => {
    setPage(at);
    if (isOpen.current) return;
    isOpen.current = true;
    setOpen(true);
    setList(null);
    setAsked(null);
    setForceLp(now.current.saved.forceLp);
    setDryRun(dry ?? now.current.saved.dryRun);
    const where = now.current.openPage();
    void load(async () => {
      await now.current.sync();
      const own = await getRunChoices();
      const row = rowOfPage(own.what, where, now.current.functionOfItem);
      const solve = row?.available ? row.id : GRID;
      return solve === own.solve ? own : getRunChoices(solve, own.with);
    });
  }, [load]);

  const close = useCallback(() => {
    turn.current += 1;
    isOpen.current = false;
    setOpen(false);
  }, []);

  /** Ask again for the same choice, after something it is read from changed. */
  const refresh = useCallback(() => {
    void load(async () => {
      await now.current.sync();
      return getRunChoices(list?.solve, list?.with);
    });
  }, [load, list]);

  /** What `start` hands on, or null while the choice is not known or cannot run. */
  const start: RunStart | null = list && !asked && !error && list.ok && row
    ? { solve: list.solve, with: list.with, way: row.way, blocks: list.options, forceLp, dryRun: dryRun && !row.without.dryRun }
    : null;

  return { open, page, setPage, openBox, close, chooseWhat, toggle, refresh, list, shown, row, pending: !list || asked !== null, error, start, forceLp, setForceLp, dryRun, setDryRun };
}

export type RunBox = ReturnType<typeof useRunBox>;
