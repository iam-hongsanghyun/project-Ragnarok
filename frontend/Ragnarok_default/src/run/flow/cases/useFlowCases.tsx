/** Modules and cases on the Flow screen: what the buttons do, and the windows they open. The Flow itself is held and saved by `FlowView`. */
import React, { useCallback, useEffect, useRef, useState } from 'react';
import type { SectionProps } from 'app/shell/tabs/sectionProps';
import type { FunctionMenu } from 'app/shell/tabs/types';
import { addCase, addModule, applyCase, changeCase, fetchFlowModules, type ChangedFlow, type Under } from '../api/flowApi';
import { boxesAbove, caseOf, moduleBox, mustChoose, placesOf, runsOfCases, savedFromWindow, withoutBranches } from '../logic/cases';
import type { FlowDefinition, FlowGroup, FlowModule, FlowNode, FlowPlan, SolveChoice } from '../logic/types';
import { CaseWindow } from './CaseWindow';
import { groupForModule, parentsAt, type Spot } from '../logic/adding';
import { CaseResults, UnderDialog } from './FlowDialogs';

interface Options {
  flow: FlowDefinition;
  plan: FlowPlan | null;
  menus: readonly FunctionMenu[];
  sections?: SectionProps;
  /** Show the Flow and save it. */
  commit: (flow: FlowDefinition) => void;
  say: (text: string) => void;
  /** Show a group of the Flow. */
  show: (groupId: string) => void;
}

/** `boxes`: those that it can hang under; else those of the module `groupId`. */
type Asked = { what: string; groupId?: string; boxes?: FlowNode[]; work: (under: Under) => void };
type Window = { flow: FlowDefinition; groupId: string; caseId: string; view: 'inputs' | 'compare' };

export function useFlowCases({ flow, plan, menus, sections, commit, say, show }: Options) {
  const [modules, setModules] = useState<FlowModule[]>([]);
  const [solveChoices, setSolveChoices] = useState<SolveChoice[]>([]);
  const [solves, setSolves] = useState(''); // what the solve box below a new module solves; blank = as its pages do, else the grid
  const [busy, setBusy] = useState(false);
  const [asked, setAsked] = useState<Asked | null>(null);
  const [open, setOpen] = useState<Window | null>(null);
  const [results, setResults] = useState<string | null>(null);
  const now = useRef(flow);
  now.current = flow;

  useEffect(() => {
    let live = true;
    fetchFlowModules().then((found) => { if (live) { setModules(found.modules ?? []); setSolveChoices(found.solveChoices ?? []); } }).catch((e) => { if (live) say(`The modules could not be read: ${e instanceof Error ? e.message : String(e)}`); });
    return () => { live = false; };
  }, [say]);

  const job = useCallback(async (work: () => Promise<void>) => {
    setBusy(true);
    try { await work(); } catch (e) { say(e instanceof Error ? e.message : String(e)); } finally { setBusy(false); }
  }, [say]);
  /** The server answers with the changed Flow. It is taken only when the one it was asked about is still on the screen. */
  const change = useCallback((work: (flow: FlowDefinition) => Promise<ChangedFlow>, done: (answer: ChangedFlow) => string) => job(async () => {
    const sent = now.current;
    const answer = await work(sent);
    if (now.current !== sent) throw new Error('The Flow was changed in the meantime, so nothing was added. Do it again.');
    commit(answer.flow);
    if (answer.groupId) show(answer.groupId);
    say(done(answer));
  }), [commit, job, say, show]);

  const menuOf = (group?: FlowGroup) => menus.find((m) => m.id === group?.module);
  const labelOf = (id: string) => modules.find((m) => m.id === id)?.label ?? id;

  const solveLabel = (id: string) => solveChoices.find((c) => c.id === id)?.label ?? id;
  const placeModule = (id: string, spot: Spot, under?: Under) => change((f) => {
    const place = groupForModule(f, spot);
    return addModule(place.flow, id, { under, solves: solves || undefined, into: place.into });
  }, () => `${labelOf(id)} was added with a case that follows the project. Open the case to change it. The box below it solves: ${solveLabel(solves || (modules.find((m) => m.id === id)?.solves ?? ''))}.`);
  /** Say under which of these boxes it hangs, where there are several. */
  const askUnder = (what: string, boxes: FlowNode[], work: (under: string[]) => void) => {
    const ids = boxes.map((n) => n.id);
    if (boxes.length > 1) setAsked({ what, boxes, work: (under) => work(under === 'all' || !under ? ids : under) }); else work(ids);
  };
  const hangModule = (id: string, spot: Spot) => askUnder(labelOf(id), parentsAt(flow, spot, 'module'), (under) => void placeModule(id, spot, under.length > 0 ? under : undefined));
  const newCase = (groupId: string) => {
    const work = (under?: Under) => void change((f) => addCase(f, groupId, { under }), () => 'A case was added. It follows the project until you change it.');
    if (mustChoose(flow, groupId)) setAsked({ what: 'the new case', groupId, work }); else work();
  };
  const copyCase = (node: FlowNode) => void change((f) => addCase(f, node.groupId, { copyOf: String(node.params.caseId) }), () => `${node.name} was copied with its differences.`);
  const hangUnder = (node: FlowNode) => setAsked({
    what: node.name, groupId: node.groupId,
    work: (under) => void change((f) => changeCase(f, node.groupId, String(node.params.caseId), { under }), () => `${node.name} hangs there too, with a solve of its own in each place.`),
  });
  const keep = (node: FlowNode) => {
    const kept = Boolean(caseOf(flow, node)?.kept);
    void change((f) => changeCase(f, node.groupId, String(node.params.caseId), { keep: !kept }), () => (kept ? `${node.name} follows the project again, apart from its own differences.` : `${node.name} keeps the values of now, whatever the project does.`));
  };
  const apply = (node: FlowNode) => {
    const held = caseOf(flow, node);
    if (!held || !window.confirm(`Write what differs in ${held.name} into the project? The project itself is changed, as if it was edited on the pages of the module.`)) return;
    void job(async () => {
      const { applied } = await applyCase(now.current, node.groupId, held.id);
      await sections?.onSessionReload?.(); // the model on the screen; a changed setting comes by its own event
      say(`Written into the project: ${[...applied.sheets, ...applied.settings].join(', ') || 'nothing, for the case does not differ'}.${applied.notes.length > 0 ? ` ${applied.notes.join(' ')}` : ''}`);
    });
  };
  /** Take away this place of a case; with the last one the case itself goes. */
  const remove = (node: FlowNode) => {
    const { flow: next, removed } = withoutBranches(flow, [node.id]);
    const last = placesOf(flow, String(node.params.caseId)).length === 1;
    const below = removed.filter((n) => n.id !== node.id).map((n) => n.name);
    const text = `${last ? `Delete the case ${node.name} with its differences` : `Take ${node.name} away from this place`}${below.length > 0 ? `, and what hangs below it: ${below.join(', ')}` : ''}? The project stays as it is.`;
    if (!window.confirm(text)) return;
    commit(next);
  };
  const openCase = (groupId: string, caseId: string, view: Window['view'] = 'inputs') => {
    if (sections) setOpen({ flow: now.current, groupId, caseId, view });
  };

  const box = results ? moduleBox(flow, results) : undefined;
  const windows = (
    <>
      {asked && (
        <UnderDialog
          what={asked.what} boxes={asked.boxes ?? boxesAbove(flow, asked.groupId!)} groupName={(n) => flow.groups.find((g) => g.id === n.groupId)?.name ?? ''}
          onChoose={(under) => { setAsked(null); asked.work(under); }} onClose={() => setAsked(null)}
        />
      )}
      {open && sections && (
        <CaseWindow
          key={`${open.groupId}/${open.caseId}/${open.view}`} {...open} menu={menuOf(moduleBox(open.flow, open.groupId))}
          onSave={(draft) => { commit(savedFromWindow(now.current, open.flow, draft, open.groupId)); say('The cases were saved in the Flow. The project is as it was.'); }}
          onClose={() => setOpen(null)}
        />
      )}
      {box && <CaseResults name={box.name} runs={runsOfCases(flow, box.id, plan)} Results={menuOf(box)?.ComparedRuns} onClose={() => setResults(null)} />}
    </>
  );

  return { modules, solveChoices, solves, setSolves, busy, windows, askUnder, hangModule, newCase, copyCase, hangUnder, keep, apply, remove, openCase, openResults: setResults };
}
