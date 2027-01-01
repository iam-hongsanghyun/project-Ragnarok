/**
 * Model view — workbook input editor.
 *
 * Three independent columns side-by-side:
 *   Tree (component → static / temporal sheets) · Table · Map.
 * Each column scrolls on its own. File ops live in the toolbar above.
 *
 * The view file is a thin shell: layout + selection state. The tree,
 * table and map are each their own component.
 */
import React, { useEffect, useState } from 'react';
import { usePersistedState } from 'app/hooks/usePersistedState';
import {
  GridRow,
  Primitive,
  SheetName,
  TableSel,
  TsSheetName,
  WorkbookModel,
} from 'app/types';
import { ModelIssue } from 'app/validation/issue';
import { DateFormat } from 'app/project_settings/logic/types';
import type { FileToolbarProps } from 'app/register/taken';
import type { PlantChange } from 'app/composites/logic/plants';
import { CompositeSyncBar } from 'app/composites/CompositeSyncBar';
import { OwnedRowsNote } from './OwnedRowsNote';
import { SheetTree } from './SheetTree';
import { NetworkPane } from './sld/NetworkPane';
import { TablesPane } from './grid/TablesPane';
import { ResizablePanels } from 'app/shell/ResizablePanels';
import { use } from 'app/register/register';

const FileToolbar = use('files.FileToolbar');

export interface ModelViewProps extends FileToolbarProps {
  model: WorkbookModel;

  // Map
  bounds: ReturnType<typeof import('app/utils/helpers').getBounds>;
  busIndex: ReturnType<typeof import('app/utils/helpers').getBusIndex>;

  // Table
  onUpdateRow: (sheet: SheetName, rowIndex: number, col: string, val: Primitive) => void;
  onAddRow: (sheet: SheetName) => void;
  onDeleteRow: (sheet: SheetName, rowIndex: number) => void;
  onAddColumn: (sheet: SheetName, col: string, defaultValue: string | number | boolean) => void;
  onDeleteColumn: (sheet: SheetName, col: string) => void;
  onRenameColumn: (sheet: SheetName, oldCol: string, newCol: string) => void;
  onClearTable: (sheet: SheetName) => void;
  onImportTsSheet: (sheet: TsSheetName, rows: GridRow[]) => void;
  /** A temporal sheet was written straight to the session from the table pane —
   *  re-read the session meta so the tree's row counts stay truthful. */
  onTsSheetChanged?: (sheet: string) => void;
  /** Push the browser's working model to the session, and pull it back: a transform of a series writes the log, which has static sheets. */
  onSessionSync?: () => Promise<void>;
  onSessionReload?: () => Promise<void>;
  onBulkPaste: (
    sheet: SheetName,
    edits: { rowIndex: number; col: string; val: Primitive }[],
    extraRows: number,
  ) => void;
  modelIssues: ModelIssue[];
  jumpTo: { sheet: string; rowIndex: number } | null;
  currencySymbol: string;
  dateFormat: DateFormat;
  /** Session series-sheet row counts (temporal sheets live server-side). */
  seriesSheetCounts?: Record<string, number>;
  /** Apply a plant change set (re-derive composites after a RAGNAROK_Composites edit). */
  onApplyPlantChange?: (change: PlantChange, label: string) => void | Promise<void>;
  /** Open a composite in the Composites tab. */
  onOpenComposite?: (plantId?: string) => void;
  /** Open a composite's edit form in a popup over the Model tab. */
  onEditComposite?: (plantId: string) => void;
}

export function ModelView(props: ModelViewProps) {
  const [sel, setSel] = usePersistedState<TableSel>('ui:model-sel', { kind: 'static', sheet: 'buses' });
  // a click in the single-line diagram: a composite opens its edit popup, anything else selects its row in the grid
  const [diagramJump, setDiagramJump] = useState<{ sheet: string; rowIndex: number } | null>(null);
  useEffect(() => { setDiagramJump(null); }, [props.jumpTo]);   // a jump requested elsewhere wins over the last diagram click
  const selectElement = (sheet: string, name: string) => {
    if (sheet === 'RAGNAROK_Composites' && props.onEditComposite) { props.onEditComposite(name); return; }
    const rowIndex = (props.model[sheet] ?? []).findIndex((r) => String(r.name ?? '') === name);
    if (rowIndex >= 0) setDiagramJump({ sheet, rowIndex });
  };

  return (
    <div className="model-view">
      <FileToolbar {...props} />
      <ResizablePanels id="model" direction="horizontal" className="model-columns" initialSizes={[20, 40, 40]} minSize={160}>
        <section className="model-column model-column-tree">
          <SheetTree
            model={props.model}
            issues={props.modelIssues}
            sel={sel}
            onSelChange={setSel}
            seriesSheetCounts={props.seriesSheetCounts}
          />
        </section>
        <section className="model-column model-column-table" data-tour="model-table">
          {props.onApplyPlantChange && <CompositeSyncBar model={props.model} onApply={props.onApplyPlantChange} />}
          {sel.kind === 'static' && (!sel.sheet.startsWith('RAGNAROK') || sel.sheet === 'RAGNAROK_Composites') && (
            <OwnedRowsNote sheet={sel.sheet} rows={(props.model[sel.sheet] ?? []) as GridRow[]} onOpenComposite={props.onOpenComposite ? () => props.onOpenComposite?.() : undefined} />
          )}
          <TablesPane
            model={props.model}
            sel={sel}
            onSelChange={setSel}
            onUpdate={props.onUpdateRow}
            onOpenOwner={props.onEditComposite}
            onAddRow={props.onAddRow}
            onDeleteRow={props.onDeleteRow}
            onAddColumn={props.onAddColumn}
            onDeleteColumn={props.onDeleteColumn}
            onRenameColumn={props.onRenameColumn}
            onClearTable={props.onClearTable}
            onImportTsSheet={props.onImportTsSheet}
            onTsSheetChanged={props.onTsSheetChanged}
            onSessionSync={props.onSessionSync}
            onSessionReload={props.onSessionReload}
            // Temporal sheets are editable in the Model tab too: a profile
            // seeded or imported here has to be fillable where the user is
            // already editing sheets. The snapshot column stays locked.
            editableTs
            onBulkPaste={props.onBulkPaste}
            issues={props.modelIssues}
            jumpTo={diagramJump ?? props.jumpTo}
            currencySymbol={props.currencySymbol}
            dateFormat={props.dateFormat}
            showAttrDoc
          />
        </section>
        <section className="model-column model-column-map">
          <NetworkPane model={props.model} bounds={props.bounds} busIndex={props.busIndex} onSelect={selectElement} />
        </section>
      </ResizablePanels>
    </div>
  );
}
