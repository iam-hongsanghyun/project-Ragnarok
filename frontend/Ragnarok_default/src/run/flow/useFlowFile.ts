/** File-level Import / Export hook for Flow so both `File → Files` and `Flow` share one implementation. */
import { useCallback, useRef } from 'react';
import type React from 'react';
import type { WorkspaceTab } from 'app/types';
import { downloadFlowJson, exportFlowRemote, importFlowRemote } from './api/flowApi';
import type { FlowDefinition, FlowPackage } from './logic/types';

export function useFlowFile({
  setStatus,
  setTab,
  onModelReload,
}: {
  setStatus: (msg: string) => void;
  setTab: (tab: WorkspaceTab) => void;
  onModelReload: () => Promise<void>;
}) {
  const flowImportInputRef = useRef<HTMLInputElement | null>(null);

  const handleExportFlow = useCallback(async (includeModel = false) => {
    try {
      const pkg = await exportFlowRemote(includeModel);
      downloadFlowJson(pkg);
      setStatus(`Exported Flow "${pkg.flow.name}" (${pkg.mode}).`);
    } catch (err) {
      setStatus(`Flow export failed: ${err instanceof Error ? err.message : String(err)}`);
    }
  }, [setStatus]);

  const handleImportFlow = useCallback(async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = '';
    if (!file) return;
    try {
      const text = await file.text();
      const parsed = JSON.parse(text) as FlowPackage | FlowDefinition;
      const hasModel = Boolean((parsed as FlowPackage).model && Object.keys((parsed as FlowPackage).model ?? {}).length > 0);
      const out = await importFlowRemote(parsed, hasModel);
      if (out.modelLoaded) {
        await onModelReload();
      }
      setTab('Flow');
      setStatus(`Imported Flow "${out.flow.name}" (${out.flow.groups.length} groups, ${out.flow.nodes.length} boxes).`);
    } catch (err) {
      setStatus(`Flow import failed: ${err instanceof Error ? err.message : String(err)}`);
    }
  }, [onModelReload, setStatus, setTab]);

  return { flowImportInputRef, handleImportFlow, handleExportFlow };
}
