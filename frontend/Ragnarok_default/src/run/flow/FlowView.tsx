/**
 * Flow — graphical project process & layered scenario tree (Experimental).
 *
 * Left pane: user-defined process groups (directories) and `↻ Loop` containers
 *   (rename, collapse/expand, add, insert in middle, reorder, delete group).
 * Right pane: individual step boxes, Feedback/Carry boxes, and scenario branches
 *   inside each group's horizontal band, with live SVG connector curves for
 *   parent-child branches and dashed purple arrows for cross-branch side-feeds.
 */
import React, { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { ViewPaneHeader, ViewPanel } from 'app/components/primitives';
import { usePersistedState } from 'app/hooks/usePersistedState';
import { ResizablePanels } from 'app/shell/ResizablePanels';
import { APP_STATE_LIVE_EVENT } from 'app/project_settings/logic/appState';
import {
  downloadFlowJson,
  exportFlowRemote,
  fetchFlow,
  importFlowRemote,
  planFlowRemote,
  runFlowRemote,
  saveFlowRemote,
} from './api/flowApi';
import {
  addNodeInGroup,
  copyBox,
  deleteGroup,
  deleteNode,
  insertGroup,
  moveGroup,
  moveNode,
  pasteBoxIntoTargets,
  renameGroup,
  renameNode,
  reorderNodeInGroup,
  setGroupParentLoop,
  summarizeNodeDelta,
  toggleCollapseGroup,
  updateGroupLoop,
  updateNodeKind,
  updateNodeParams,
  updateNodeSideFeeds,
  type CopiedBox,
} from './logic/ops';
import {
  createDefaultFlow,
  createTrackBTemplateFlow,
  type FlowDefinition,
  type FlowGroup,
  type FlowNode,
  type FlowPackage,
  type FlowPlan,
} from './logic/types';
import { FlowNodeInspector } from './FlowNodeInspector';

export interface FlowViewProps {
  onModelReload?: () => Promise<void>;
  onQueueChanged?: () => Promise<void>;
}

interface ConnectorLine {
  key: string;
  d: string;
  dashed: boolean;
  label?: string;
  lx?: number;
  ly?: number;
}

export function FlowView({ onModelReload, onQueueChanged }: FlowViewProps) {
  const [flow, setFlow] = useState<FlowDefinition>(createDefaultFlow);
  const [plan, setPlan] = useState<FlowPlan | null>(null);
  const [viewMode, setViewMode] = usePersistedState<'selected' | 'all'>('ragnarok:flow:viewMode', 'selected');
  const [activeGroupId, setActiveGroupId] = useState<string | null>('grp-base');
  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(null);
  const [editingGroupId, setEditingGroupId] = useState<string | null>(null);
  const [editingNodeId, setEditingNodeId] = useState<string | null>(null);
  const [clipboard, setClipboard] = useState<CopiedBox | null>(null);
  const [pasteTargetIds, setPasteTargetIds] = useState<string[]>([]);
  const [draggingNodeId, setDraggingNodeId] = useState<string | null>(null);
  const [activeYearByLoop, setActiveYearByLoop] = useState<Record<string, string>>({});
  const [notice, setNotice] = useState<string>('');
  const [busy, setBusy] = useState(false);
  const [lastEval, setLastEval] = useState<Array<Record<string, unknown>>>([]);
  const [connectors, setConnectors] = useState<{ w: number; h: number; lines: ConnectorLine[] }>({ w: 0, h: 0, lines: [] });

  const importRef = useRef<HTMLInputElement | null>(null);
  const saveTimerRef = useRef<number | null>(null);
  const canvasRef = useRef<HTMLDivElement | null>(null);
  const canvasInnerRef = useRef<HTMLDivElement | null>(null);

  const loadFromServer = useCallback(async () => {
    try {
      const res = await fetchFlow();
      setFlow(res.flow);
      setPlan(res.plan);
    } catch {
      // Offline / unit-test fallback keeps starter flow.
    }
  }, []);

  useEffect(() => {
    void loadFromServer();
    const onLive = (ev: Event) => {
      const keys = (ev as CustomEvent<string[]>).detail ?? [];
      if (keys.some((k) => k.startsWith('ragnarok:flow:'))) {
        void loadFromServer();
      }
    };
    window.addEventListener(APP_STATE_LIVE_EVENT, onLive);
    return () => window.removeEventListener(APP_STATE_LIVE_EVENT, onLive);
  }, [loadFromServer]);

  const commitFlow = useCallback((next: FlowDefinition) => {
    setFlow(next);
    if (saveTimerRef.current) window.clearTimeout(saveTimerRef.current);
    saveTimerRef.current = window.setTimeout(() => {
      void saveFlowRemote(next)
        .then((res) => setPlan(res.plan))
        .catch((err) => setNotice(`Save failed: ${err instanceof Error ? err.message : String(err)}`));
    }, 250);
  }, []);

  const loopGroups = useMemo(() => flow.groups.filter((g) => g.kind === 'loop'), [flow.groups]);
  const groupById = useMemo(() => new Map(flow.groups.map((g) => [g.id, g])), [flow.groups]);
  const nodeById = useMemo(() => new Map(flow.nodes.map((n) => [n.id, n])), [flow.nodes]);
  const selectedNode = selectedNodeId ? nodeById.get(selectedNodeId) ?? null : null;

  // Keep activeGroupId pointing to an existing group when Flow changes.
  const effectiveActiveGroupId = useMemo(() => {
    if (activeGroupId && flow.groups.some((g) => g.id === activeGroupId)) return activeGroupId;
    return flow.groups[0]?.id ?? null;
  }, [activeGroupId, flow.groups]);

  // Groups shown in the right canvas: either only the selected group (or selected Loop + its child groups), or all groups.
  const visibleGroups = useMemo(() => {
    if (viewMode === 'all' || !effectiveActiveGroupId) return flow.groups;
    const active = flow.groups.find((g) => g.id === effectiveActiveGroupId);
    if (!active) return flow.groups;
    if (active.kind === 'loop') {
      return flow.groups.filter((g) => g.id === active.id || g.parentLoopId === active.id);
    }
    return [active];
  }, [flow.groups, viewMode, effectiveActiveGroupId]);

  const visibleGroupIds = useMemo(() => new Set(visibleGroups.map((g) => g.id)), [visibleGroups]);

  // In Selected-group mode, collect outside upstream (parent / side-feed sources) and downstream (children / side-feed consumers) nodes
  // so we can render compact name pills above and below the selected group with real SVG connector arrows.
  const { incomingPortals, outgoingPortals } = useMemo(() => {
    if (viewMode !== 'selected') return { incomingPortals: [] as FlowNode[], outgoingPortals: [] as FlowNode[] };
    const inVisible = flow.nodes.filter((n) => visibleGroupIds.has(n.groupId));
    const inVisibleIds = new Set(inVisible.map((n) => n.id));
    const upMap = new Map<string, FlowNode>();
    const downMap = new Map<string, FlowNode>();

    for (const n of inVisible) {
      if (n.parentId && !inVisibleIds.has(n.parentId)) {
        const p = nodeById.get(n.parentId);
        if (p) upMap.set(p.id, p);
      }
      for (const sf of n.sideFeeds ?? []) {
        if (!inVisibleIds.has(sf.fromNodeId)) {
          const src = nodeById.get(sf.fromNodeId);
          if (src) upMap.set(src.id, src);
        }
      }
    }
    for (const n of flow.nodes) {
      if (inVisibleIds.has(n.id)) continue;
      if (n.parentId && inVisibleIds.has(n.parentId)) {
        downMap.set(n.id, n);
      }
      for (const sf of n.sideFeeds ?? []) {
        if (inVisibleIds.has(sf.fromNodeId)) {
          downMap.set(n.id, n);
        }
      }
    }
    return {
      incomingPortals: Array.from(upMap.values()),
      outgoingPortals: Array.from(downMap.values()),
    };
  }, [flow.nodes, viewMode, visibleGroupIds, nodeById]);

  const handleSelectGroup = useCallback((groupId: string) => {
    setActiveGroupId(groupId);
    if (viewMode === 'all') {
      const band = canvasInnerRef.current?.querySelector<HTMLElement>(`[data-flow-band="${groupId}"]`);
      band?.scrollIntoView({ behavior: 'smooth', block: 'start' });
    }
  }, [viewMode]);

  const handleSelectNode = useCallback((node: FlowNode) => {
    setSelectedNodeId(node.id);
    setActiveGroupId(node.groupId);
  }, []);

  // In 'all' mode, scrolling the right canvas highlights whichever group band is at the top of the viewport.
  const handleCanvasScroll = useCallback(() => {
    if (viewMode !== 'all') return;
    const scroller = canvasRef.current;
    const inner = canvasInnerRef.current;
    if (!scroller || !inner) return;
    const topEdge = scroller.getBoundingClientRect().top + 36;
    let bestId: string | null = null;
    inner.querySelectorAll<HTMLElement>('[data-flow-band]').forEach((band) => {
      const r = band.getBoundingClientRect();
      if (r.top <= topEdge && r.bottom > topEdge) {
        bestId = band.dataset.flowBand ?? null;
      }
    });
    if (bestId) setActiveGroupId(bestId);
  }, [viewMode]);

  const stepStatusMap = useMemo(() => {
    const map = new Map<string, string>();
    for (const s of plan?.steps ?? []) {
      map.set(`${s.nodeId}:${s.iteration}`, s.status);
    }
    return map;
  }, [plan]);

  // Measure rendered boxes and draw smooth SVG Bézier connectors (parent→child + dashed side-feeds).
  const measureConnectors = useCallback(() => {
    const host = canvasInnerRef.current;
    if (!host) return;
    const hostRect = host.getBoundingClientRect();
    if (hostRect.width === 0 || hostRect.height === 0) return;

    const rects = new Map<string, { x: number; y: number; w: number; h: number }>();
    host.querySelectorAll<HTMLElement>('[data-flow-node], [data-flow-portal]').forEach((el) => {
      const id = el.dataset.flowNode || el.dataset.flowPortal;
      if (!id) return;
      const r = el.getBoundingClientRect();
      rects.set(id, { x: r.left - hostRect.left, y: r.top - hostRect.top, w: r.width, h: r.height });
    });

    const lines: ConnectorLine[] = [];
    for (const node of flow.nodes) {
      const dst = rects.get(node.id);
      if (!dst) continue;
      if (node.parentId) {
        const src = rects.get(node.parentId);
        if (src) {
          const sameRow = Math.abs(src.y - dst.y) < Math.min(src.h, dst.h) * 0.6;
          if (sameRow) {
            const x1 = src.x + src.w;
            const y1 = src.y + src.h / 2;
            const x2 = dst.x;
            const y2 = dst.y + dst.h / 2;
            const mx = (x1 + x2) / 2;
            lines.push({ key: `p:${node.parentId}->${node.id}`, d: `M ${x1} ${y1} C ${mx} ${y1}, ${mx} ${y2}, ${x2} ${y2}`, dashed: false });
          } else {
            const x1 = src.x + src.w / 2;
            const y1 = src.y + src.h;
            const x2 = dst.x + dst.w / 2;
            const y2 = dst.y;
            const dy = Math.max(22, Math.abs(y2 - y1) * 0.45);
            lines.push({ key: `p:${node.parentId}->${node.id}`, d: `M ${x1} ${y1} C ${x1} ${y1 + dy}, ${x2} ${y2 - dy}, ${x2} ${y2}`, dashed: false });
          }
        }
      }
      for (const sf of node.sideFeeds ?? []) {
        const src = rects.get(sf.fromNodeId);
        if (!src) continue;
        const vertical = Math.abs(src.y - dst.y) >= Math.min(src.h, dst.h) * 0.6;
        if (vertical) {
          const x1 = src.x + src.w / 2;
          const y1 = src.y + src.h;
          const x2 = dst.x + dst.w / 2;
          const y2 = dst.y;
          const dy = Math.max(22, Math.abs(y2 - y1) * 0.45);
          lines.push({
            key: `sf:${sf.fromNodeId}->${node.id}:${sf.targetParam}`,
            d: `M ${x1} ${y1} C ${x1} ${y1 + dy}, ${x2} ${y2 - dy}, ${x2} ${y2}`,
            dashed: true,
            label: sf.varName,
            lx: (x1 + x2) / 2,
            ly: (y1 + y2) / 2 - 4,
          });
        } else {
          const x1 = src.x + src.w;
          const y1 = src.y + src.h * 0.45;
          const x2 = dst.x;
          const y2 = dst.y + dst.h * 0.45;
          const dx = Math.max(36, Math.abs(x2 - x1) * 0.4);
          lines.push({
            key: `sf:${sf.fromNodeId}->${node.id}:${sf.targetParam}`,
            d: `M ${x1} ${y1} C ${x1 + dx} ${y1}, ${x2 - dx} ${y2}, ${x2} ${y2}`,
            dashed: true,
            label: sf.varName,
            lx: (x1 + x2) / 2,
            ly: (y1 + y2) / 2 - 6,
          });
        }
      }
    }
    setConnectors({ w: host.scrollWidth, h: host.scrollHeight, lines });
  }, [flow.nodes]);

  useLayoutEffect(() => {
    measureConnectors();
    const host = canvasInnerRef.current;
    if (!host || typeof ResizeObserver === 'undefined') return undefined;
    const ro = new ResizeObserver(() => measureConnectors());
    ro.observe(host);
    window.addEventListener('resize', measureConnectors);
    return () => {
      ro.disconnect();
      window.removeEventListener('resize', measureConnectors);
    };
  }, [measureConnectors, flow.groups, selectedNodeId, viewMode, effectiveActiveGroupId]);

  const handleDeleteGroup = (group: FlowGroup) => {
    const childCount = flow.nodes.filter((n) => n.groupId === group.id).length;
    if (childCount > 0 && !window.confirm(`Delete directory "${group.name}" and all ${childCount} box(es) inside it?`)) {
      return;
    }
    commitFlow(deleteGroup(flow, group.id));
    if (selectedNode && selectedNode.groupId === group.id) setSelectedNodeId(null);
  };

  const handleImportFile = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = '';
    if (!file) return;
    setBusy(true);
    try {
      const parsed = JSON.parse(await file.text()) as FlowPackage | FlowDefinition;
      const hasModel = Boolean((parsed as FlowPackage).model && Object.keys((parsed as FlowPackage).model ?? {}).length > 0);
      const res = await importFlowRemote(parsed, hasModel);
      setFlow(res.flow);
      setPlan(res.plan);
      setSelectedNodeId(null);
      if (res.modelLoaded) await onModelReload?.();
      setNotice(`Imported Flow "${res.flow.name}" (${res.flow.groups.length} groups, ${res.flow.nodes.length} boxes).`);
    } catch (err) {
      setNotice(`Import failed: ${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setBusy(false);
    }
  };

  const handleExport = async (includeModel: boolean) => {
    setBusy(true);
    try {
      await saveFlowRemote(flow);
      const pkg = await exportFlowRemote(includeModel);
      downloadFlowJson(pkg);
      setNotice(`Exported "${pkg.flow.name}" (${includeModel ? 'with model' : 'template'}).`);
    } catch (err) {
      setNotice(`Export failed: ${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setBusy(false);
    }
  };

  const handlePreviewPlan = async () => {
    setBusy(true);
    try {
      const nextPlan = await planFlowRemote(flow);
      setPlan(nextPlan);
      setNotice(`Plan: ${nextPlan.totalSteps} step(s) — ${nextPlan.cachedCount} cached, ${nextPlan.staleCount} stale.`);
    } catch (err) {
      setNotice(`Plan failed: ${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setBusy(false);
    }
  };

  const handleRun = async (dryRun: boolean) => {
    setBusy(true);
    try {
      await saveFlowRemote(flow);
      const out = await runFlowRemote({ dryRun });
      setFlow(out.flow);
      setPlan(out.plan);
      setLastEval(out.evaluations ?? []);
      if (out.submittedJobs.length > 0) await onQueueChanged?.();
      setNotice(
        dryRun
          ? `Dry run complete (${out.plan.totalSteps} step(s) checked).`
          : `Flow run submitted: ${out.submittedJobs.length} solve job(s) queued.`,
      );
    } catch (err) {
      setNotice(`Run failed: ${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setBusy(false);
    }
  };

  const handlePasteMulti = () => {
    if (!clipboard || pasteTargetIds.length === 0) return;
    const targets = pasteTargetIds
      .map((id) => nodeById.get(id))
      .filter((n): n is FlowNode => Boolean(n))
      .map((n) => ({ groupId: n.groupId, parentId: n.id }));
    const { flow: next, createdIds } = pasteBoxIntoTargets(flow, clipboard, targets);
    commitFlow(next);
    setPasteTargetIds([]);
    setNotice(`Pasted "${clipboard.nodes[0].name}" into ${createdIds.length} branch(es).`);
  };

  const loopOfGroup = (g: FlowGroup): FlowGroup | null => (
    g.kind === 'loop' ? g : (g.parentLoopId ? loopGroups.find((l) => l.id === g.parentLoopId) ?? null : null)
  );

  return (
    <ViewPanel name="flow">
      <input
        ref={importRef}
        type="file"
        accept=".json,.flow.json,application/json"
        hidden
        onChange={(e) => { void handleImportFile(e); }}
      />

      <ViewPaneHeader variant="toolbar" className="flow-toolbar">
        <input
          type="text"
          className="flow-title-input"
          aria-label="Flow name"
          value={flow.name}
          onChange={(e) => commitFlow({ ...flow, name: e.target.value })}
        />
        <div className="view-toolbar-sep" />
        <button type="button" className="tb-btn" disabled={busy} onClick={() => importRef.current?.click()}>
          Import Flow
        </button>
        <button type="button" className="tb-btn" disabled={busy} onClick={() => { void handleExport(false); }}>
          Export Flow
        </button>
        <button
          type="button"
          className="tb-btn tb-btn--muted"
          disabled={busy}
          title="Export Flow together with the working workbook model"
          onClick={() => { void handleExport(true); }}
        >
          Export + Model
        </button>
        <div className="view-toolbar-sep" />
        <button
          type="button"
          className="tb-btn tb-btn--muted"
          disabled={busy}
          onClick={() => {
            commitFlow(createTrackBTemplateFlow());
            setSelectedNodeId(null);
            setNotice('Loaded Track-B example Flow (Cap → Common Carbon → Yearly WACC Loop).');
          }}
        >
          Track B Example
        </button>
        <button type="button" className="tb-btn tb-btn--muted" disabled={busy} onClick={() => { void handlePreviewPlan(); }}>
          Preview Plan
        </button>
        <div className="view-toolbar-sep" />
        <div className="flow-mode-switch" role="group" aria-label="Right pane view mode">
          <button
            type="button"
            data-flow-view-mode="selected"
            className={`tb-btn${viewMode === 'selected' ? ' flow-mode-btn--active' : ' tb-btn--muted'}`}
            title="Show only the selected group (or Loop) on the right"
            onClick={() => setViewMode('selected')}
          >
            Selected group
          </button>
          <button
            type="button"
            data-flow-view-mode="all"
            className={`tb-btn${viewMode === 'all' ? ' flow-mode-btn--active' : ' tb-btn--muted'}`}
            title="Show every group stacked on the right"
            onClick={() => setViewMode('all')}
          >
            All groups
          </button>
        </div>
        <div className="flow-toolbar-right">
          {clipboard && (
            <span className="flow-clipboard-pill">
              Copied: <strong>{clipboard.nodes[0].name}</strong>
              {pasteTargetIds.length > 0 && (
                <button type="button" className="tb-btn" onClick={handlePasteMulti}>
                  Paste ({pasteTargetIds.length})
                </button>
              )}
              <button type="button" className="tb-btn tb-btn--muted" onClick={() => { setClipboard(null); setPasteTargetIds([]); }}>
                Clear
              </button>
            </span>
          )}
          <button type="button" className="tb-btn tb-btn--muted" disabled={busy} onClick={() => { void handleRun(true); }}>
            Dry Run
          </button>
          <button type="button" className="tb-btn flow-run-btn" disabled={busy} onClick={() => { void handleRun(false); }}>
            Run Flow
          </button>
        </div>
      </ViewPaneHeader>

      {notice && <div className="flow-status-bar" role="status">{notice}</div>}

      <div className="flow-workspace">
        <ResizablePanels id="flow-split-v2" direction="horizontal" className="flow-panels" initialSizes={[22, 78]} minSize={240}>
          {/* ── Left pane: Process groups (user-defined directories & Loop containers) ── */}
          <div className="flow-left-pane" aria-label="Process groups">
            <div className="flow-pane-header">
              <span className="flow-pane-title">Process groups</span>
              <div className="flow-pane-actions">
                <button
                  type="button"
                  className="flow-tiny-btn"
                  data-flow-add-group
                  onClick={() => commitFlow(insertGroup(flow, flow.groups.length))}
                >
                  + Group
                </button>
                <button
                  type="button"
                  className="flow-tiny-btn"
                  data-flow-add-loop
                  onClick={() => commitFlow(insertGroup(flow, flow.groups.length, { kind: 'loop', name: 'Yearly loop' }))}
                >
                  + ↻ Loop
                </button>
              </div>
            </div>

            <div className="flow-group-list">
              {flow.groups.map((group, idx) => {
                const count = flow.nodes.filter((n) => n.groupId === group.id).length;
                const nested = Boolean(group.parentLoopId);
                const isActive = group.id === effectiveActiveGroupId
                  || (viewMode === 'selected' && Boolean(group.parentLoopId) && group.parentLoopId === effectiveActiveGroupId);
                return (
                  <React.Fragment key={group.id}>
                    {idx > 0 && (
                      <div className="flow-group-spine">
                        <span className="flow-spine-arrow" aria-hidden="true">↓</span>
                        <button
                          type="button"
                          className="flow-spine-insert"
                          title="Insert a group here"
                          onClick={() => commitFlow(insertGroup(flow, idx, { parentLoopId: group.parentLoopId }))}
                        >
                          + insert
                        </button>
                      </div>
                    )}
                    <div
                      data-flow-group={group.id}
                      aria-current={isActive ? 'true' : undefined}
                      className={`flow-group-card${group.kind === 'loop' ? ' is-loop' : ''}${nested ? ' is-nested' : ''}${isActive ? ' is-active' : ''}`}
                      onClick={() => handleSelectGroup(group.id)}
                    >
                      <div className="flow-group-top">
                        <button
                          type="button"
                          className="flow-collapse-btn"
                          aria-label={group.collapsed ? 'Expand group' : 'Collapse group'}
                          onClick={(e) => {
                            e.stopPropagation();
                            commitFlow(toggleCollapseGroup(flow, group.id));
                          }}
                        >
                          {group.collapsed ? '▸' : '▾'}
                        </button>
                        {group.kind === 'loop' && <span className="flow-loop-tag">↻</span>}
                        {editingGroupId === group.id ? (
                          <input
                            type="text"
                            autoFocus
                            className="flow-group-name"
                            aria-label={`Group name ${group.name}`}
                            value={group.name}
                            onClick={(e) => e.stopPropagation()}
                            onBlur={() => setEditingGroupId(null)}
                            onKeyDown={(e) => {
                              if (e.key === 'Enter' || e.key === 'Escape') setEditingGroupId(null);
                            }}
                            onChange={(e) => commitFlow(renameGroup(flow, group.id, e.target.value))}
                          />
                        ) : (
                          <span
                            className="flow-group-name-text"
                            title="Click to open · double-click to rename"
                            onDoubleClick={(e) => {
                              e.stopPropagation();
                              setEditingGroupId(group.id);
                            }}
                          >
                            {group.name}
                          </span>
                        )}
                        {group.kind !== 'loop' && <span className="flow-group-count">{count}</span>}
                      </div>

                      {group.kind === 'loop' && group.loop && (
                        <div className="flow-loop-controls" onClick={(e) => e.stopPropagation()}>
                          <select
                            className="flow-input flow-input--sm"
                            value={group.loop.mode}
                            onChange={(e) => commitFlow(updateGroupLoop(flow, group.id, { mode: e.target.value as 'years' | 'convergence' }))}
                          >
                            <option value="years">Years</option>
                            <option value="convergence">Convergence</option>
                          </select>
                          {group.loop.mode === 'years' ? (
                            <input
                              type="text"
                              className="flow-input flow-input--sm"
                              aria-label="Loop years"
                              value={group.loop.years.join(', ')}
                              onChange={(e) => {
                                const yrs = e.target.value.split(/[,\s]+/).map((s) => Number(s)).filter((n) => Number.isInteger(n) && n > 0);
                                if (yrs.length > 0) commitFlow(updateGroupLoop(flow, group.id, { years: yrs }));
                              }}
                            />
                          ) : (
                            <input
                              type="number"
                              step="0.005"
                              className="flow-input flow-input--sm"
                              aria-label="Convergence tolerance"
                              value={group.loop.tolerance}
                              onChange={(e) => commitFlow(updateGroupLoop(flow, group.id, { tolerance: Number(e.target.value) || 0.01 }))}
                            />
                          )}
                        </div>
                      )}

                      <div className="flow-group-actions">
                        <button
                          type="button"
                          className="flow-icon-btn"
                          title="Rename group"
                          onClick={(e) => { e.stopPropagation(); setEditingGroupId(group.id); }}
                        >
                          ✎
                        </button>
                        <button
                          type="button"
                          className="flow-icon-btn"
                          title="Insert group below"
                          onClick={(e) => { e.stopPropagation(); commitFlow(insertGroup(flow, idx + 1, { parentLoopId: group.kind === 'loop' ? group.id : group.parentLoopId })); }}
                        >
                          +
                        </button>
                        <button
                          type="button"
                          className="flow-icon-btn"
                          disabled={idx === 0}
                          title="Move group up"
                          onClick={(e) => { e.stopPropagation(); commitFlow(moveGroup(flow, group.id, -1)); }}
                        >
                          ↑
                        </button>
                        <button
                          type="button"
                          className="flow-icon-btn"
                          disabled={idx === flow.groups.length - 1}
                          title="Move group down"
                          onClick={(e) => { e.stopPropagation(); commitFlow(moveGroup(flow, group.id, 1)); }}
                        >
                          ↓
                        </button>
                        {group.kind === 'group' && loopGroups.length > 0 && (
                          <select
                            className="flow-tiny-select"
                            aria-label="Parent loop"
                            value={group.parentLoopId ?? ''}
                            onClick={(e) => e.stopPropagation()}
                            onChange={(e) => commitFlow(setGroupParentLoop(flow, group.id, e.target.value || null))}
                          >
                            <option value="">No loop</option>
                            {loopGroups.map((lg) => <option key={lg.id} value={lg.id}>↻ {lg.name}</option>)}
                          </select>
                        )}
                        <button
                          type="button"
                          className="flow-icon-btn is-danger"
                          title="Delete group and all boxes inside it"
                          onClick={(e) => { e.stopPropagation(); handleDeleteGroup(group); }}
                        >
                          ✕
                        </button>
                      </div>
                    </div>
                  </React.Fragment>
                );
              })}
            </div>
          </div>

          {/* ── Right pane: Group-banded flowchart canvas + Inspector drawer ── */}
          <div className="flow-right-pane">
            <div ref={canvasRef} className="flow-canvas" aria-label="Scenario tree canvas" onScroll={handleCanvasScroll}>
              <div ref={canvasInnerRef} className="flow-canvas-inner">
                {connectors.lines.length > 0 && (
                  <svg
                    className="flow-connectors-svg"
                    width={connectors.w}
                    height={connectors.h}
                    aria-hidden="true"
                  >
                    <defs>
                      <marker id="flow-arrow-solid" markerWidth="8" markerHeight="8" refX="7" refY="4" orient="auto">
                        <path d="M0,1 L7,4 L0,7 Z" fill="#94a3b8" />
                      </marker>
                      <marker id="flow-arrow-dashed" markerWidth="8" markerHeight="8" refX="7" refY="4" orient="auto">
                        <path d="M0,1 L7,4 L0,7 Z" fill="#7c3aed" />
                      </marker>
                    </defs>
                    {connectors.lines.map((ln) => (
                      <g key={ln.key}>
                        <path
                          d={ln.d}
                          fill="none"
                          stroke={ln.dashed ? '#7c3aed' : '#94a3b8'}
                          strokeWidth={ln.dashed ? 1.75 : 1.6}
                          strokeDasharray={ln.dashed ? '5 4' : undefined}
                          markerEnd={ln.dashed ? 'url(#flow-arrow-dashed)' : 'url(#flow-arrow-solid)'}
                        />
                        {ln.label && ln.lx != null && ln.ly != null && (
                          <text x={ln.lx} y={ln.ly} textAnchor="middle" className="flow-connector-label">
                            {ln.label}
                          </text>
                        )}
                      </g>
                    ))}
                  </svg>
                )}

                {incomingPortals.length > 0 && (
                  <div className="flow-portal-row flow-portal-row--in" aria-label="Incoming from previous groups">
                    {incomingPortals.map((pn) => {
                      const gName = groupById.get(pn.groupId)?.name ?? '';
                      return (
                        <button
                          key={pn.id}
                          type="button"
                          data-flow-portal={pn.id}
                          className="flow-portal-pill"
                          title={`Jump to ${gName} → ${pn.name}`}
                          onClick={() => {
                            handleSelectGroup(pn.groupId);
                            setSelectedNodeId(pn.id);
                          }}
                        >
                          <span className="flow-portal-group">{gName}</span>
                          <span className="flow-portal-name">{pn.name}</span>
                        </button>
                      );
                    })}
                  </div>
                )}

                {visibleGroups.map((group) => {
                  const nodes = flow.nodes
                    .filter((n) => n.groupId === group.id)
                    .sort((a, b) => a.order - b.order || a.id.localeCompare(b.id));
                  const loop = loopOfGroup(group);
                  const loopYears = loop?.loop?.mode === 'years' ? loop.loop.years.map(String) : [];
                  const activeIter = (loop ? activeYearByLoop[loop.id] : undefined) ?? loopYears[0] ?? 'default';
                  const isBandActive = group.id === effectiveActiveGroupId;

                  return (
                    <section
                      key={group.id}
                      data-flow-band={group.id}
                      className={`flow-band${group.kind === 'loop' ? ' is-loop-header' : ''}${group.parentLoopId ? ' is-in-loop' : ''}${isBandActive ? ' is-active-band' : ''}`}
                      onClick={() => setActiveGroupId(group.id)}
                      onDragOver={(e) => e.preventDefault()}
                      onDrop={(e) => {
                        e.preventDefault();
                        const dragged = draggingNodeId || e.dataTransfer.getData('text/plain');
                        if (dragged) {
                          commitFlow(moveNode(flow, dragged, { groupId: group.id }));
                          setDraggingNodeId(null);
                        }
                      }}
                    >
                      <header className="flow-band-header">
                        <span className="flow-band-title">
                          {group.kind === 'loop' && <span className="flow-loop-tag">↻ Loop</span>}
                          {group.name}
                        </span>
                        {loop && loopYears.length > 0 && group.kind === 'loop' && (
                          <div className="flow-year-tabs" role="tablist" aria-label="Loop years">
                            {loopYears.map((yr) => (
                              <button
                                key={yr}
                                type="button"
                                role="tab"
                                aria-selected={activeIter === yr}
                                className={`flow-tiny-btn${activeIter === yr ? ' is-active' : ''}`}
                                onClick={() => setActiveYearByLoop((prev) => ({ ...prev, [loop.id]: yr }))}
                              >
                                {yr}
                              </button>
                            ))}
                          </div>
                        )}
                        {group.kind !== 'loop' && (
                          <button
                            type="button"
                            className="flow-tiny-btn"
                            data-flow-add-branch={group.id}
                            onClick={() => {
                              const defaultParent = nodes[0]?.parentId ?? flow.nodes[0]?.id ?? null;
                              const { flow: next, node } = addNodeInGroup(flow, group.id, {
                                parentId: defaultParent,
                                kind: group.name.toLowerCase().includes('solve') ? 'solve' : 'edit',
                              });
                              commitFlow(next);
                              setSelectedNodeId(node.id);
                            }}
                          >
                            + Branch
                          </button>
                        )}
                      </header>

                      {!group.collapsed && group.kind !== 'loop' && (
                        <div className="flow-band-boxes">
                          {nodes.length === 0 && (
                            <div className="flow-band-empty">
                              Empty directory — click <strong>+ Branch</strong> or drag a box here.
                            </div>
                          )}
                          {nodes.map((node, nIdx) => {
                            const deltas = summarizeNodeDelta(node);
                            const cacheStatus = node.cache?.[activeIter]?.status
                              ?? stepStatusMap.get(`${node.id}:${activeIter}`)
                              ?? 'stale';
                            const isSelected = node.id === selectedNodeId;
                            const isPasteTarget = pasteTargetIds.includes(node.id);

                            return (
                              <div
                                key={node.id}
                                data-flow-node={node.id}
                                draggable
                                onDragStart={(e) => {
                                  setDraggingNodeId(node.id);
                                  e.dataTransfer.setData('text/plain', node.id);
                                }}
                                onDragOver={(e) => e.preventDefault()}
                                onDrop={(e) => {
                                  e.preventDefault();
                                  e.stopPropagation();
                                  const dragged = draggingNodeId || e.dataTransfer.getData('text/plain');
                                  if (dragged && dragged !== node.id) {
                                    commitFlow(moveNode(flow, dragged, { parentId: node.id }));
                                    setDraggingNodeId(null);
                                    setNotice(`Attached box onto branch "${node.name}".`);
                                  }
                                }}
                                className={`flow-box flow-box--${node.kind}${isSelected ? ' is-selected' : ''}`}
                                onClick={(e) => {
                                  e.stopPropagation();
                                  handleSelectNode(node);
                                }}
                              >
                                <div className="flow-box-top">
                                  <span className={`flow-status-dot is-${cacheStatus}`} title={cacheStatus} />
                                  {editingNodeId === node.id ? (
                                    <input
                                      type="text"
                                      autoFocus
                                      className="flow-box-name"
                                      aria-label={`Box name ${node.name}`}
                                      value={node.name}
                                      onClick={(e) => e.stopPropagation()}
                                      onBlur={() => setEditingNodeId(null)}
                                      onKeyDown={(e) => {
                                        if (e.key === 'Enter' || e.key === 'Escape') setEditingNodeId(null);
                                      }}
                                      onChange={(e) => commitFlow(renameNode(flow, node.id, e.target.value))}
                                    />
                                  ) : (
                                    <span
                                      className="flow-box-name-text"
                                      title="Click to edit · double-click to rename"
                                      onDoubleClick={(e) => {
                                        e.stopPropagation();
                                        setEditingNodeId(node.id);
                                      }}
                                    >
                                      {node.name}
                                    </span>
                                  )}
                                  <span className="flow-kind-pill">{node.kind}</span>
                                </div>

                                <div className="flow-box-deltas">
                                  {deltas.map((chip, cIdx) => (
                                    <button
                                      key={cIdx}
                                      type="button"
                                      className={`flow-delta-chip${chip.startsWith('⇠') ? ' is-sidefeed' : ''}`}
                                      title="Click to edit values"
                                      onClick={(e) => {
                                        e.stopPropagation();
                                        handleSelectNode(node);
                                      }}
                                    >
                                      {chip}
                                    </button>
                                  ))}
                                </div>

                                <div className="flow-box-actions">
                                  <button
                                    type="button"
                                    className="flow-icon-btn"
                                    title="Add sibling branch in this group"
                                    onClick={(e) => {
                                      e.stopPropagation();
                                      const { flow: next, node: created } = addNodeInGroup(flow, group.id, {
                                        parentId: node.parentId,
                                        kind: node.kind,
                                        name: `${node.name} alt`,
                                      });
                                      commitFlow(next);
                                      setSelectedNodeId(created.id);
                                    }}
                                  >
                                    +Branch
                                  </button>
                                  <button
                                    type="button"
                                    className="flow-icon-btn"
                                    title="Add sub-step below inside this group"
                                    onClick={(e) => {
                                      e.stopPropagation();
                                      const { flow: next, node: created } = addNodeInGroup(flow, group.id, {
                                        parentId: node.id,
                                        kind: node.kind === 'policy' ? 'solve' : 'edit',
                                        name: `${node.name} step`,
                                      });
                                      commitFlow(next);
                                      setSelectedNodeId(created.id);
                                    }}
                                  >
                                    +Step
                                  </button>
                                  <button
                                    type="button"
                                    className="flow-icon-btn"
                                    disabled={nIdx === 0}
                                    title="Move earlier inside this group"
                                    onClick={(e) => { e.stopPropagation(); commitFlow(reorderNodeInGroup(flow, node.id, -1)); }}
                                  >
                                    ↑
                                  </button>
                                  <button
                                    type="button"
                                    className="flow-icon-btn"
                                    disabled={nIdx === nodes.length - 1}
                                    title="Move later inside this group"
                                    onClick={(e) => { e.stopPropagation(); commitFlow(reorderNodeInGroup(flow, node.id, 1)); }}
                                  >
                                    ↓
                                  </button>
                                  <button
                                    type="button"
                                    className="flow-icon-btn"
                                    title="Copy box to paste into other scenario branches"
                                    onClick={(e) => {
                                      e.stopPropagation();
                                      const copied = copyBox(flow, node.id, false);
                                      if (copied) {
                                        setClipboard(copied);
                                        setPasteTargetIds([]);
                                        setNotice(`Copied "${node.name}". Click Paste on target branch(es).`);
                                      }
                                    }}
                                  >
                                    Copy
                                  </button>
                                  {clipboard && (
                                    <>
                                      <button
                                        type="button"
                                        className="flow-icon-btn"
                                        title="Paste copied box onto this branch"
                                        onClick={(e) => {
                                          e.stopPropagation();
                                          const { flow: next } = pasteBoxIntoTargets(flow, clipboard, [{ groupId: group.id, parentId: node.id }]);
                                          commitFlow(next);
                                          setNotice(`Pasted "${clipboard.nodes[0].name}" under "${node.name}".`);
                                        }}
                                      >
                                        Paste
                                      </button>
                                      <label className="flow-tiny-check" title="Select for multi-branch paste" onClick={(e) => e.stopPropagation()}>
                                        <input
                                          type="checkbox"
                                          checked={isPasteTarget}
                                          onChange={(e) => setPasteTargetIds((prev) => (
                                            e.target.checked ? [...prev, node.id] : prev.filter((x) => x !== node.id)
                                          ))}
                                        />
                                        Multi
                                      </label>
                                    </>
                                  )}
                                  <button
                                    type="button"
                                    className="flow-icon-btn is-danger"
                                    title="Delete box"
                                    onClick={(e) => {
                                      e.stopPropagation();
                                      commitFlow(deleteNode(flow, node.id));
                                      if (selectedNodeId === node.id) setSelectedNodeId(null);
                                    }}
                                  >
                                    ✕
                                  </button>
                                </div>
                              </div>
                            );
                          })}
                        </div>
                      )}
                    </section>
                  );
                })}

                {outgoingPortals.length > 0 && (
                  <div className="flow-portal-row flow-portal-row--out" aria-label="Outgoing to next groups">
                    {outgoingPortals.map((pn) => {
                      const gName = groupById.get(pn.groupId)?.name ?? '';
                      return (
                        <button
                          key={pn.id}
                          type="button"
                          data-flow-portal={pn.id}
                          className="flow-portal-pill"
                          title={`Jump to ${gName} → ${pn.name}`}
                          onClick={() => {
                            handleSelectGroup(pn.groupId);
                            setSelectedNodeId(pn.id);
                          }}
                        >
                          <span className="flow-portal-group">{gName}</span>
                          <span className="flow-portal-name">{pn.name}</span>
                        </button>
                      );
                    })}
                  </div>
                )}

                {lastEval.length > 0 && (
                  <section className="flow-eval-panel">
                    <h4>Evaluation summary</h4>
                    {lastEval.map((ev, i) => {
                      const rows = (Array.isArray(ev.rows) ? ev.rows : []) as Array<Record<string, unknown>>;
                      return (
                        <div key={i} className="flow-eval-card">
                          <strong>{String(ev.name ?? 'Evaluation')}</strong>
                          {rows.length === 0 ? (
                            <p className="sg-setting-hint">No solved runs collected yet.</p>
                          ) : (
                            <table className="flow-eval-table">
                              <thead>
                                <tr>
                                  <th>Branch</th>
                                  <th>Year</th>
                                  <th>Status</th>
                                  <th>Total cost</th>
                                  <th>Social cost</th>
                                  <th>CO₂</th>
                                </tr>
                              </thead>
                              <tbody>
                                {rows.map((r, rIdx) => (
                                  <tr key={rIdx}>
                                    <td>{String(r.name ?? '')}</td>
                                    <td>{String(r.iteration ?? '')}</td>
                                    <td>{String(r.status ?? '')}</td>
                                    <td>{r.totalCost != null ? Number(r.totalCost).toLocaleString() : '—'}</td>
                                    <td>{r.socialCost != null ? Number(r.socialCost).toLocaleString() : '—'}</td>
                                    <td>{r.co2Emissions != null ? Number(r.co2Emissions).toLocaleString() : '—'}</td>
                                  </tr>
                                ))}
                              </tbody>
                            </table>
                          )}
                        </div>
                      );
                    })}
                  </section>
                )}
              </div>
            </div>

            {selectedNode && (
              <FlowNodeInspector
                flow={flow}
                node={selectedNode}
                onClose={() => setSelectedNodeId(null)}
                onRename={(name) => commitFlow(renameNode(flow, selectedNode.id, name))}
                onChangeKind={(kind) => commitFlow(updateNodeKind(flow, selectedNode.id, kind))}
                onChangeParent={(parentId) => commitFlow(moveNode(flow, selectedNode.id, { parentId }))}
                onChangeParams={(params) => commitFlow(updateNodeParams(flow, selectedNode.id, params))}
                onChangeSideFeeds={(sf) => commitFlow(updateNodeSideFeeds(flow, selectedNode.id, sf))}
              />
            )}
          </div>
        </ResizablePanels>
      </div>
    </ViewPanel>
  );
}
