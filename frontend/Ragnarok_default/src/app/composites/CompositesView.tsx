/**
 * CompositesView — the one composite builder: composites in this model (with their connections), add / edit one, the rules that act
 * on them, and their results. Everything is built into the core model through the plant change set (`onApplyPlantChange`); the
 * results read stored runs. No separate engine.
 *
 * With `part` it shows only the types that part of the power system registered (`backend/app/composites/types.py`) and the plants of
 * those types; without it, every composite. The parts mount it: `component/generation/plants/GenerationPlantsView`,
 * `component/storage/plants/StoragePlantsView`, `component/demand/p2x/P2XPlantsView`. `rules` and `runResults` are what a part adds to it.
 */
import { usePersistedState } from 'app/hooks/usePersistedState';
import React from 'react';
import { TopTab, ViewPaneHeader, ViewPanel } from 'app/components/primitives';
import type { TopTabItem } from 'app/components/primitives';
import type { WorkbookModel } from 'app/types';
import { plantCards, type PlantCard, type PlantChange } from 'app/composites/logic/plants';
import type { ReportRunOption } from 'app/session/api/runs';
import { fetchPlantTypes, type PlantType } from './api';
import { CompositeForm } from './CompositeForm';
import { CompositeTable } from './CompositeTable';
import { PlaceForm } from './PlaceForm';
import { ResultsSection } from './ResultsSection';
import './composites.css';

type Section = 'model' | 'add' | 'place' | 'rules' | 'results';
const SECTIONS: TopTabItem<Section>[] = [
  { id: 'model', label: 'In this model' },
  { id: 'add', label: 'Add a composite' },
  { id: 'place', label: 'Place on buses' },
  { id: 'rules', label: 'Rules' },
  { id: 'results', label: 'Results' },
];

/** What the app hands to the builder, whichever part opens it. */
export interface CompositesHostProps {
  model: WorkbookModel;
  discountRate: number;
  currencySymbol: string;
  onApplyPlantChange: (change: PlantChange, label: string) => void | Promise<void>;
  /** A composite to open for editing (the Build map's marker click). Cleared through `onFocusHandled`. */
  focusPlantId?: string | null;
  onFocusHandled?: () => void;
  /** Open "Add a composite" with this bus in the electricity port. Cleared through `onBusHandled`. */
  focusBus?: string | null;
  onBusHandled?: () => void;
}
/** A block of the Rules section, brought by a part. */
export interface CompositeRulesProps { model: WorkbookModel; onEdit: (plant: PlantCard) => void }
/** A block under the results table of a run, brought by a part. */
export interface CompositeRunResultsProps { model: WorkbookModel; runs: ReportRunOption[]; run: string }

interface Props extends CompositesHostProps {
  /** Show only what this part registered: `generation`, `storage` or `demand`. */
  part?: string;
  /** The Rules section; it is not shown without any. */
  rules?: Array<React.ComponentType<CompositeRulesProps>>;
  runResults?: Array<React.ComponentType<CompositeRunResultsProps>>;
}

/** The types of a part (`undefined` until the server has answered); nothing is asked for without a part. */
function usePartTypes(part?: string): { types?: PlantType[]; error: string | null } {
  const [state, setState] = React.useState<{ types?: PlantType[]; error: string | null }>({ error: null });
  React.useEffect(() => {
    if (!part) { setState({ error: null }); return undefined; }
    let live = true;
    fetchPlantTypes(part)
      .then((types) => { if (live) setState({ types, error: null }); })
      .catch((e: unknown) => { if (live) setState({ error: e instanceof Error ? e.message : 'could not load composite types' }); });
    return () => { live = false; };
  }, [part]);
  return state;
}

export function CompositesView({ model, discountRate, currencySymbol, onApplyPlantChange, focusPlantId, onFocusHandled, focusBus, onBusHandled, part, rules = [], runResults = [] }: Props) {
  const [stored, setSection] = usePersistedState<Section>(part ? `ui:composites:${part}:section` : 'ui:composites:section', 'model');
  const sections = SECTIONS.filter((s) => s.id !== 'rules' || rules.length > 0);
  const section = sections.some((s) => s.id === stored) ? stored : 'model';
  const { types, error } = usePartTypes(part);
  const ready = !part || types !== undefined;
  const [editing, setEditing] = React.useState<PlantCard | null>(null);
  const [placeSource, setPlaceSource] = React.useState<PlantCard | null>(null);

  React.useEffect(() => {
    if (!focusPlantId) return;
    const card = plantCards(model).find((c) => c.plantId === focusPlantId);
    if (card?.editable) { setEditing(card); setSection('add'); }
    onFocusHandled?.();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [focusPlantId]);

  const [startBus, setStartBus] = React.useState<string | undefined>();
  React.useEffect(() => {
    if (!focusBus) return;
    setEditing(null);
    setStartBus(focusBus);
    setSection('add');
    onBusHandled?.();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [focusBus]);

  const edit = (card: PlantCard) => { setEditing(card); setSection('add'); };
  const apply = async (change: PlantChange, label: string) => {
    await onApplyPlantChange(change, label);
    setStartBus(undefined);
    setSection('model');
  };

  return (
    <ViewPanel name="composites">
      <ViewPaneHeader variant="analytics">
        <TopTab items={sections} active={section} onChange={(s) => { if (s !== 'add') { setEditing(null); setStartBus(undefined); } setSection(s); }} ariaLabel="Composites sections" />
      </ViewPaneHeader>
      <div className="cmp-scroll">
        {!ready && section !== 'rules' && <p className={error ? 'cmp-error' : 'cmp-note'} role={error ? 'alert' : undefined}>{error ?? 'Loading composite types...'}</p>}
        {ready && section === 'model' && <CompositeTable model={model} types={types} onEdit={edit} onPlace={(c) => { setPlaceSource(c); setSection('place'); }} onApply={onApplyPlantChange} focusPlantId={focusPlantId} />}
        {ready && section === 'add' && (
          <CompositeForm model={model} part={part} onApply={apply} editing={editing} discountRate={discountRate} startBus={startBus}
            onDoneEditing={() => { setEditing(null); setSection('model'); }} />
        )}
        {ready && section === 'place' && <PlaceForm key={placeSource?.plantId ?? 'none'} model={model} types={types} onApply={apply} initialSource={placeSource} />}
        {section === 'rules' && <div className="cmp-rules">{rules.map((Rules, i) => <Rules key={i} model={model} onEdit={edit} />)}</div>}
        {ready && section === 'results' && <ResultsSection model={model} part={part} currencySymbol={currencySymbol} runResults={runResults} />}
      </div>
    </ViewPanel>
  );
}
