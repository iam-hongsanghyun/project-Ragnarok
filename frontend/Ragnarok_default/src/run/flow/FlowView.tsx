/**
 * Flow — graphical project process & layered scenario tree (Experimental).
 *
 * One grid with a row for each group. Left: the process groups and `↻ Loop` containers
 *   (`FlowRailCell`: rename, fold, new group, reorder, delete).
 * Right: the band of the group with its boxes, Feedback/Carry boxes, and scenario branches
 *   inside each group's horizontal band, with live 90° orthogonal SVG connectors for
 *   parent-child branches and dashed purple arrows for cross-branch side-feeds.
 */
import React, { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { ViewPaneHeader, ViewPanel } from 'app/components/primitives';
import { APP_STATE_LIVE_EVENT } from 'app/project_settings/logic/appState';
import {
  downloadFlowJson,
  exportFlowRemote,
  fetchFlow,
  importFlowRemote,
  planFlowRemote,
  runFlowRemote,
  saveAssumptionsSheet,
  saveFlowRemote,
} from './api/flowApi';
import {
  FLOW_BOX_DEFAULT_H,
  FLOW_BOX_W,
  FLOW_STAGE_PAD,
  computeConnectorRoute,
  copyBox,
  deleteGroup,
  deleteNode,
  layoutGroupBoxes,
  moveNode,
  pasteBoxIntoTargets,
  pickConnectorAnchorMode,
  renameNode,
  reorderNodeInGroup,
  resetGroupPositions,
  setNodePosition,
  snapNodePosition,
  summarizeNodeDelta,
  updateNodeKind,
  updateNodeParams,
  updateNodeSideFeeds,
  type CopiedBox,
} from './logic/ops';
import {
  createDefaultFlow,
  type AssumptionRow,
  type FlowDefinition,
  type FlowGroup,
  type FlowNode,
  type FlowPackage,
  type FlowPlan,
} from './logic/types';
import { FlowAssumptionsPanel } from './FlowAssumptionsPanel';
import type { SectionProps } from 'app/shell/tabs/sectionProps';
import type { FunctionMenu } from 'app/shell/tabs/types';
import { AddPanel } from './cases/AddPanel';
import { FlowRailCell } from './FlowRailCell';
import { addables, addBoxAt, addGroupAt, parentsAt, withGroup, type Addable, type Spot } from './logic/adding';
import { useFlowCases } from './cases/useFlowCases';
import { caseOf, renameCase, withoutBranches } from './logic/cases';
import { FlowNodeInspector } from './FlowNodeInspector';

export interface FlowViewProps {
  onModelReload?: () => Promise<void>;
  onQueueChanged?: () => Promise<void>;
  /** The menus of the app; the window of a case shows the pages of its module from them. */
  menus?: readonly FunctionMenu[];
  sections?: SectionProps;
  /** How many jobs of the queue have ended. When one more has, the results of the boxes are read again. */
  finishedJobs?: number;
}

const NO_MENUS: readonly FunctionMenu[] = [];

/** How many solves a Flow makes, in words. */
const solvesText = (plan: FlowPlan | null): string => (plan?.solves ? ` It makes ${plan.solves.total} solve(s), ${plan.solves.toRun} of them without a result.` : '');

interface ConnectorLine {
  key: string;
  d: string;
  dashed: boolean;
  label?: string;
  lx?: number;
  ly?: number;
}

export function FlowView({ onModelReload, onQueueChanged, menus = NO_MENUS, sections, finishedJobs = 0 }: FlowViewProps) {
  const [flow, setFlow] = useState<FlowDefinition>(createDefaultFlow);
  const [plan, setPlan] = useState<FlowPlan | null>(null);
  const [assumptions, setAssumptions] = useState<AssumptionRow[]>([]);
  const [showAssumptions, setShowAssumptions] = useState(false);
  const [savingAssumptions, setSavingAssumptions] = useState(false);
  const [activeGroupId, setActiveGroupId] = useState<string | null>('grp-base');
  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(null);
  /** Where + was pressed: what is chosen goes there. */
  const [adding, setAdding] = useState<(Spot & { anchor: HTMLElement }) | null>(null);
  const [editingNodeId, setEditingNodeId] = useState<string | null>(null);
  const [clipboard, setClipboard] = useState<CopiedBox | null>(null);
  const [pasteTargetIds, setPasteTargetIds] = useState<string[]>([]);
  const [dragPos, setDragPos] = useState<{ id: string; groupId: string; x: number; y: number } | null>(null);
  const dragMetaRef = useRef<{
    id: string;
    groupId: string;
    startClientX: number;
    startClientY: number;
    origX: number;
    origY: number;
    latestX: number;
    latestY: number;
    peers: Array<{ x: number; y: number }>;
    moved: boolean;
  } | null>(null);
  const suppressClickRef = useRef(false);
  const [boxHeights, setBoxHeights] = useState<Record<string, number>>({});
  const [activeYearByLoop, setActiveYearByLoop] = useState<Record<string, string>>({});
  const [notice, setNotice] = useState<string>('');
  const [busy, setBusy] = useState(false);
  const [lastEval, setLastEval] = useState<Array<Record<string, unknown>>>([]);
  const [connectors, setConnectors] = useState<{ w: number; h: number; lines: ConnectorLine[] }>({ w: 0, h: 0, lines: [] });

  const importRef = useRef<HTMLInputElement | null>(null);
  const saveTimerRef = useRef<number | null>(null);
  const canvasInnerRef = useRef<HTMLDivElement | null>(null);

  const loadFromServer = useCallback(async () => {
    try {
      const res = await fetchFlow();
      setFlow(withGroup(res.flow));
      setPlan(res.plan);
      if (Array.isArray(res.assumptions)) setAssumptions(res.assumptions);
    } catch {
      // Offline / unit-test fallback keeps starter flow.
    }
  }, []);

  const handleSaveAssumptions = useCallback(async (rows: AssumptionRow[]) => {
    setSavingAssumptions(true);
    try {
      const saved = await saveAssumptionsSheet(rows);
      setAssumptions(saved);
      const nextPlan = await planFlowRemote(flow);
      setPlan(nextPlan);
      setNotice(`Saved ${saved.length} assumption(s) to RAGNAROK_Assumptions — plan refreshed (${nextPlan.staleCount} stale).`);
    } finally {
      setSavingAssumptions(false);
    }
  }, [flow]);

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

  const commitFlow = useCallback((wanted: FlowDefinition) => {
    const next = withGroup(wanted);
    setFlow(next);
    if (saveTimerRef.current) window.clearTimeout(saveTimerRef.current);
    saveTimerRef.current = window.setTimeout(() => {
      saveTimerRef.current = null;
      void saveFlowRemote(next)
        .then((res) => setPlan(res.plan))
        .catch((err) => setNotice(`Save failed: ${err instanceof Error ? err.message : String(err)}`));
    }, 250);
  }, []);

  // A result that came in belongs to its box. What is not saved yet goes first.
  const seenJobs = useRef(finishedJobs);
  useEffect(() => {
    if (seenJobs.current === finishedJobs) return;
    seenJobs.current = finishedJobs;
    if (!saveTimerRef.current) void loadFromServer();
  }, [finishedJobs, loadFromServer]);

  const showGroup = useCallback((groupId: string) => {
    setActiveGroupId(groupId);
    window.setTimeout(() => canvasInnerRef.current?.querySelector(`[data-flow-band="${groupId}"]`)?.scrollIntoView?.({ block: 'nearest' }), 0);
  }, []);
  const cases = useFlowCases({ flow, plan, menus, sections, commit: commitFlow, say: setNotice, show: showGroup });

  const handleAdd = (chosen: Addable) => {
    const spot = adding;
    setAdding(null);
    if (!spot) return;
    const { added } = chosen;
    if (added.what === 'module') { cases.hangModule(added.id, spot); return; }
    if (added.what === 'case') { cases.newCase(spot.groupId); return; }
    if (added.what === 'box') {
      cases.askUnder(chosen.label, parentsAt(flow, spot, added.kind), (under) => {
        const { flow: next, node } = addBoxAt(flow, spot, added.kind, under);
        commitFlow(next);
        handleSelectNode(node);
      });
      return;
    }
    commitFlow(addGroupAt(flow, spot.groupId, added.what));
  };
  /** The + of a band, or of a box: what it adds goes there. */
  const plusOf = (group: FlowGroup, node?: FlowNode) => (
    <button
      type="button" className={`${node ? 'flow-icon-btn' : 'flow-tiny-btn'} flow-plus`} data-flow-add={node?.id ?? group.id} disabled={busy || cases.busy}
      aria-label={node ? `Add below ${node.name}` : `Add to ${group.name}`} title={node ? 'Add something below this box' : 'Add something here'}
      aria-haspopup="dialog" aria-expanded={adding?.groupId === group.id && adding.nodeId === node?.id}
      onClick={(e) => { e.stopPropagation(); setAdding({ groupId: group.id, nodeId: node?.id, anchor: e.currentTarget }); }}
    >
      +
    </button>
  );
  const offered = useMemo(() => (adding ? addables(flow, adding, cases.modules) : []), [adding, flow, cases.modules]);

  const loopGroups = useMemo(() => flow.groups.filter((g) => g.kind === 'loop'), [flow.groups]);
  const groupById = useMemo(() => new Map(flow.groups.map((g) => [g.id, g])), [flow.groups]);
  const nodeById = useMemo(() => new Map(flow.nodes.map((n) => [n.id, n])), [flow.nodes]);
  const selectedNode = selectedNodeId ? nodeById.get(selectedNodeId) ?? null : null;

  // Keep activeGroupId pointing to an existing group when Flow changes.
  const effectiveActiveGroupId = useMemo(() => {
    if (activeGroupId && flow.groups.some((g) => g.id === activeGroupId)) return activeGroupId;
    return flow.groups[0]?.id ?? null;
  }, [activeGroupId, flow.groups]);

  const handleSelectNode = useCallback((node: FlowNode) => {
    setSelectedNodeId(node.id);
    setActiveGroupId(node.groupId);
  }, []);

  const stepStatusMap = useMemo(() => {
    const map = new Map<string, string>();
    for (const s of plan?.steps ?? []) {
      map.set(`${s.nodeId}:${s.iteration}`, s.status);
    }
    return map;
  }, [plan]);

  // Measure rendered boxes, sync actual box heights so group bands expand to wrap tall/dragged cards,
  // and draw 90° orthogonal SVG connectors whose anchor edges adapt automatically to vertical vs horizontal placement.
  const measureConnectors = useCallback(() => {
    const host = canvasInnerRef.current;
    if (!host) return;
    const hostRect = host.getBoundingClientRect();
    if (hostRect.width === 0 || hostRect.height === 0) return;

    const rects = new Map<string, { x: number; y: number; w: number; h: number }>();
    const measuredH: Record<string, number> = {};
    host.querySelectorAll<HTMLElement>('[data-flow-node]').forEach((el) => {
      const id = el.dataset.flowNode;
      if (!id) return;
      const r = el.getBoundingClientRect();
      rects.set(id, { x: r.left - hostRect.left, y: r.top - hostRect.top, w: r.width, h: r.height });
      if (r.height > 0) measuredH[id] = Math.ceil(r.height);
    });

    setBoxHeights((prev) => {
      let changed = false;
      for (const [id, h] of Object.entries(measuredH)) {
        if (Math.abs((prev[id] ?? 0) - h) > 2) {
          changed = true;
          break;
        }
      }
      return changed ? { ...prev, ...measuredH } : prev;
    });

    interface PendingEdge {
      key: string;
      srcId: string;
      dstId: string;
      src: { x: number; y: number; w: number; h: number };
      dst: { x: number; y: number; w: number; h: number };
      isCrossBand: boolean;
      dashed: boolean;
      label?: string;
      mode: ReturnType<typeof pickConnectorAnchorMode>;
    }

    const edges: PendingEdge[] = [];
    for (const node of flow.nodes) {
      const dst = rects.get(node.id);
      if (!dst) continue;
      if (node.parentId) {
        const src = rects.get(node.parentId);
        const parentNode = nodeById.get(node.parentId);
        if (src) {
          const isCrossBand = parentNode ? parentNode.groupId !== node.groupId : false;
          edges.push({
            key: `p:${node.parentId}->${node.id}`,
            srcId: node.parentId,
            dstId: node.id,
            src,
            dst,
            isCrossBand,
            dashed: false,
            mode: pickConnectorAnchorMode(src, dst, isCrossBand),
          });
        }
      }
      for (const sf of node.sideFeeds ?? []) {
        const src = rects.get(sf.fromNodeId);
        const srcNode = nodeById.get(sf.fromNodeId);
        if (!src) continue;
        const isCrossBand = srcNode ? srcNode.groupId !== node.groupId : false;
        edges.push({
          key: `sf:${sf.fromNodeId}->${node.id}:${sf.targetParam}`,
          srcId: sf.fromNodeId,
          dstId: node.id,
          src,
          dst,
          isCrossBand,
          dashed: true,
          label: sf.varName,
          mode: pickConnectorAnchorMode(src, dst, isCrossBand),
        });
      }
    }

    // Spread anchor offsets when multiple edges share the exact same side of a box so arrowheads never overlap.
    const dstBuckets = new Map<string, PendingEdge[]>();
    const srcBuckets = new Map<string, PendingEdge[]>();
    for (const e of edges) {
      const dKey = `${e.dstId}:${e.mode}`;
      const sKey = `${e.srcId}:${e.mode}`;
      dstBuckets.set(dKey, [...(dstBuckets.get(dKey) ?? []), e]);
      srcBuckets.set(sKey, [...(srcBuckets.get(sKey) ?? []), e]);
    }
    const edgeOffset = (bucket: PendingEdge[], edge: PendingEdge): number => {
      if (bucket.length <= 1) return 0;
      const idx = bucket.indexOf(edge);
      return (idx - (bucket.length - 1) / 2) * 24;
    };

    const allRectEntries = Array.from(rects.entries());
    const usedVerticalLanes: number[] = [];
    const usedHorizontalLanes: number[] = [];
    const lines: ConnectorLine[] = [];
    let maxSvgW = host.scrollWidth;
    let maxSvgH = host.scrollHeight;

    for (const e of edges) {
      const obstacles = allRectEntries
        .filter(([id]) => id !== e.srcId && id !== e.dstId)
        .map(([, r]) => r);
      const route = computeConnectorRoute(e.src, e.dst, {
        isCrossBand: e.isCrossBand,
        obstacles,
        srcOffset: edgeOffset(srcBuckets.get(`${e.srcId}:${e.mode}`) ?? [], e),
        dstOffset: edgeOffset(dstBuckets.get(`${e.dstId}:${e.mode}`) ?? [], e),
        usedVerticalLanes,
        usedHorizontalLanes,
      });
      if (route.lane != null) {
        if (route.mode === 'bottom-to-top' || route.mode === 'top-to-bottom') {
          maxSvgW = Math.max(maxSvgW, route.lane + 60);
        } else {
          maxSvgH = Math.max(maxSvgH, route.lane + 40);
        }
      }
      lines.push({
        key: e.key,
        d: route.d,
        dashed: e.dashed,
        label: e.label,
        lx: e.label ? route.lx : undefined,
        ly: e.label ? route.ly : undefined,
      });
    }
    setConnectors({ w: maxSvgW, h: maxSvgH, lines });
  }, [flow.nodes, nodeById]);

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
  }, [measureConnectors, flow.groups, selectedNodeId, effectiveActiveGroupId, dragPos, boxHeights]);

  // Smooth snapping pointer drag for repositioning boxes inside their own group band.
  useEffect(() => {
    const onMove = (e: PointerEvent) => {
      const meta = dragMetaRef.current;
      if (!meta) return;
      const dx = e.clientX - meta.startClientX;
      const dy = e.clientY - meta.startClientY;
      if (!meta.moved && Math.hypot(dx, dy) < 5) return;
      meta.moved = true;
      const snapped = snapNodePosition({ x: meta.origX + dx, y: meta.origY + dy }, meta.peers);
      meta.latestX = snapped.x;
      meta.latestY = snapped.y;
      setDragPos({ id: meta.id, groupId: meta.groupId, x: snapped.x, y: snapped.y });
    };
    const onUp = () => {
      const meta = dragMetaRef.current;
      if (!meta) return;
      dragMetaRef.current = null;
      setDragPos(null);
      if (meta.moved) {
        suppressClickRef.current = true;
        commitFlow(setNodePosition(flow, meta.id, { x: meta.latestX, y: meta.latestY }, meta.peers));
        window.setTimeout(() => { suppressClickRef.current = false; }, 0);
      }
    };
    window.addEventListener('pointermove', onMove);
    window.addEventListener('pointerup', onUp);
    return () => {
      window.removeEventListener('pointermove', onMove);
      window.removeEventListener('pointerup', onUp);
    };
  }, [commitFlow, flow]);

  const handleDeleteGroup = (group: FlowGroup) => {
    const childCount = flow.nodes.filter((n) => n.groupId === group.id).length;
    if (childCount > 0 && !window.confirm(`Delete directory "${group.name}" and all ${childCount} box(es) inside it?`)) {
      return;
    }
    // what hangs below a case was solved with it, so it goes too
    const held = flow.nodes.filter((n) => n.kind === 'case' && (n.groupId === group.id || flow.groups.some((g) => g.id === n.groupId && g.parentLoopId === group.id)));
    const { flow: rest, removed } = withoutBranches(flow, held.map((n) => n.id));
    const below = removed.filter((n) => n.groupId !== group.id).map((n) => n.name);
    if (below.length > 0 && !window.confirm(`What hangs below its cases goes with them: ${below.join(', ')}. Delete all of it?`)) return;
    commitFlow(deleteGroup(rest, group.id));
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
      setFlow(withGroup(res.flow));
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
      setNotice(`Plan: ${nextPlan.totalSteps} step(s) — ${nextPlan.cachedCount} cached, ${nextPlan.staleCount} stale.${solvesText(nextPlan)}`);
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
      setFlow(withGroup(out.flow));
      setPlan({ ...out.plan, waiting: out.waiting, loops: out.loops ?? out.plan.loops });
      setLastEval(out.evaluations ?? []);
      if (out.submittedJobs.length > 0) await onQueueChanged?.();
      setNotice(
        dryRun
          ? `Dry run complete (${out.plan.totalSteps} step(s) checked).`
          : `Flow run submitted: ${out.submittedJobs.length} solve job(s) queued.${
            out.waiting.length > 0 ? ` ${out.waiting.length} box(es) wait for a result: run again when it is there.` : ''}`,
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
        <button type="button" className="tb-btn tb-btn--muted" disabled={busy} onClick={() => { void handlePreviewPlan(); }}>
          Preview Plan
        </button>
        <button
          type="button"
          data-flow-toggle-assumptions
          className={`tb-btn${showAssumptions ? ' flow-mode-btn--active' : ' tb-btn--muted'}`}
          title="Edit universal project assumptions (RAGNAROK_Assumptions)"
          onClick={() => setShowAssumptions((v) => !v)}
        >
          Assumptions ({assumptions.length})
        </button>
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
          {plan?.solves && <span className="sg-setting-hint" title="How many solves this Flow makes, and how many have no result yet">{`${plan.solves.total} ${plan.solves.total === 1 ? 'solve' : 'solves'}, ${plan.solves.toRun} to run`}</span>}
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
        {/* One grid: a row for each group, with its cell of the rail and its band. So both have one height, whatever is in them. */}
        <div className="flow-right-pane">
          <div className="flow-canvas" aria-label="Scenario tree canvas">
            {showAssumptions && (
              <FlowAssumptionsPanel
                assumptions={assumptions}
                saving={savingAssumptions}
                onSave={handleSaveAssumptions}
                onClose={() => setShowAssumptions(false)}
              />
            )}
            <div ref={canvasInnerRef} className="flow-canvas-inner">
              <div className="flow-rail-back" aria-hidden="true" style={{ gridRow: `1 / span ${flow.groups.length}` }} />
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
                          <g>
                            <rect
                              x={ln.lx - ln.label.length * 3.4 - 6}
                              y={ln.ly - 9}
                              width={ln.label.length * 6.8 + 12}
                              height={16}
                              rx={8}
                              className="flow-connector-label-bg"
                            />
                            <text x={ln.lx} y={ln.ly + 3} textAnchor="middle" className="flow-connector-label">
                              {ln.label}
                            </text>
                          </g>
                        )}
                      </g>
                    ))}
                  </svg>
                )}

                {flow.groups.map((group, idx) => {
                  const nodes = flow.nodes
                    .filter((n) => n.groupId === group.id)
                    .sort((a, b) => a.order - b.order || a.id.localeCompare(b.id));
                  const layout = layoutGroupBoxes(nodes, boxHeights);
                  const hasCustomPos = nodes.some((n) => Boolean(n.pos));
                  const isGroupDragging = dragPos?.groupId === group.id;
                  const stageWidth = layout.boxes.reduce((m, b) => {
                    const bx = dragPos?.id === b.node.id ? dragPos.x : b.x;
                    return Math.max(m, bx + FLOW_BOX_W + FLOW_STAGE_PAD);
                  }, FLOW_BOX_W + FLOW_STAGE_PAD);
                  const stageHeight = layout.boxes.reduce((m, b) => {
                    const by = dragPos?.id === b.node.id ? dragPos.y : b.y;
                    const bh = boxHeights[b.node.id] ?? FLOW_BOX_DEFAULT_H;
                    return Math.max(m, by + bh + FLOW_STAGE_PAD);
                  }, FLOW_BOX_DEFAULT_H + FLOW_STAGE_PAD);
                  const loop = loopOfGroup(group);
                  const loopYears = loop?.loop?.mode === 'years' ? loop.loop.years.map(String) : [];
                  const activeIter = (loop ? activeYearByLoop[loop.id] : undefined) ?? loopYears[0] ?? 'default';
                  const isBandActive = group.id === effectiveActiveGroupId;

                  return (
                    <React.Fragment key={group.id}>
                    <FlowRailCell
                      flow={flow} group={group} index={idx} plan={plan} active={isBandActive} commit={commitFlow}
                      onSelect={() => setActiveGroupId(group.id)} onDelete={() => handleDeleteGroup(group)}
                    />
                    <section
                      style={{ gridRow: idx + 1 }}
                      data-flow-band={group.id}
                      className={`flow-band${group.kind === 'loop' ? ' is-loop-header' : ''}${group.parentLoopId ? ' is-in-loop' : ''}${isBandActive ? ' is-active-band' : ''}`}
                      onClick={() => setActiveGroupId(group.id)}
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
                          <div className="flow-band-header-actions">
                            {plusOf(group)}
                            {hasCustomPos && (
                              <button
                                type="button"
                                className="flow-tiny-btn"
                                title="Reset manually dragged cards back to automatic tree layout"
                                onClick={(e) => {
                                  e.stopPropagation();
                                  commitFlow(resetGroupPositions(flow, group.id));
                                }}
                              >
                                Auto-layout
                              </button>
                            )}
                            {group.module && (
                              <>
                                <button type="button" className="flow-tiny-btn" disabled={cases.busy} onClick={(e) => { e.stopPropagation(); cases.openCase(group.id, group.cases?.[0]?.id ?? '', 'compare'); }}>Compare</button>
                                <button type="button" className="flow-tiny-btn" onClick={(e) => { e.stopPropagation(); cases.openResults(group.id); }}>Results</button>
                              </>
                            )}
                          </div>
                      </header>

                      {!group.collapsed && group.kind !== 'loop' && (
                        nodes.length === 0 ? (
                          <div className="flow-band-empty">
                            Nothing is here yet. Press <strong>+</strong> to add something.
                          </div>
                        ) : (
                          <div
                            className={`flow-band-stage${isGroupDragging ? ' is-stage-dragging' : ''}`}
                            style={{ width: stageWidth, minWidth: stageWidth, height: stageHeight }}
                          >
                            {layout.boxes.map((placed, nIdx) => {
                              const { node } = placed;
                              const isDragging = dragPos?.id === node.id;
                              const x = isDragging ? dragPos.x : placed.x;
                              const y = isDragging ? dragPos.y : placed.y;
                              const deltas = summarizeNodeDelta(node, assumptions);
                              const cacheStatus = node.cache?.[activeIter]?.status
                                ?? stepStatusMap.get(`${node.id}:${activeIter}`)
                                ?? 'stale';
                              const isSelected = node.id === selectedNodeId;
                              const held = node.kind === 'case' ? caseOf(flow, node) : undefined;
                              const report = plan?.cases?.find((c) => c.nodeId === node.id);
                              const isPasteTarget = pasteTargetIds.includes(node.id);

                              return (
                                <div
                                  key={node.id}
                                  data-flow-node={node.id}
                                  style={{ left: x, top: y }}
                                  onPointerDown={(e) => {
                                    if (e.button !== 0) return;
                                    const tag = (e.target as HTMLElement).tagName;
                                    if (tag === 'INPUT' || tag === 'SELECT' || tag === 'BUTTON' || tag === 'TEXTAREA') return;
                                    const peers = layout.boxes
                                      .filter((b) => b.node.id !== node.id)
                                      .map((b) => ({ x: b.x, y: b.y }));
                                    dragMetaRef.current = {
                                      id: node.id,
                                      groupId: group.id,
                                      startClientX: e.clientX,
                                      startClientY: e.clientY,
                                      origX: x,
                                      origY: y,
                                      latestX: x,
                                      latestY: y,
                                      peers,
                                      moved: false,
                                    };
                                  }}
                                  className={`flow-box flow-box--${node.kind}${isSelected ? ' is-selected' : ''}${isDragging ? ' is-dragging' : ''}`}
                                  onClick={(e) => {
                                    e.stopPropagation();
                                    if (suppressClickRef.current) return;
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
                                      onChange={(e) => commitFlow(held ? renameCase(flow, group.id, held.id, e.target.value) : renameNode(flow, node.id, e.target.value))}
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

                                {(plan?.waiting ?? []).filter((w) => w.nodeId === node.id).slice(0, 1).map((w) => (
                                  <span key={w.iteration} className="flow-delta-chip" title="Run the Flow again when the result is there">
                                    {`Waits for ${w.waitsFor.join(', ')}${w.iteration === 'default' ? '' : ` (${w.iteration})`}`}
                                  </span>
                                ))}

                                {held && (
                                  <div className="flow-box-deltas" data-flow-case={held.id}>
                                    <span className="flow-delta-chip">{held.changes.length + Object.keys(held.settings).length === 0 ? 'As the project' : `${held.changes.length + Object.keys(held.settings).length} difference(s)`}</span>
                                    {held.kept && <span className="flow-delta-chip" title={`The values of ${held.kept.at}`}>{`Keeps the values of ${held.kept.at.slice(0, 10)}`}</span>}
                                  </div>
                                )}
                                {report?.problems.map((p) => <p key={p.text} className="sg-setting-hint" role="alert">{p.text}</p>)}
                                {report?.notes.map((text) => <p key={text} className="sg-setting-hint">{text}</p>)}

                                {!held && <div className="flow-box-deltas">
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
                                </div>}

                                {node.kind === 'case' ? (
                                  <div className="flow-box-actions is-case" onClick={(e) => e.stopPropagation()}>
                                    {plusOf(group, node)}
                                    <button type="button" className="flow-icon-btn" disabled={cases.busy || !held} onClick={() => cases.openCase(group.id, held!.id)}>Open</button>
                                    <button type="button" className="flow-icon-btn" disabled={cases.busy || !held} title="A new case with the same differences" onClick={() => cases.copyCase(node)}>Copy</button>
                                    <button type="button" className="flow-icon-btn" disabled={cases.busy || !held} title="Hang this case under more boxes, or under all" onClick={() => cases.hangUnder(node)}>Under...</button>
                                    <button type="button" className="flow-icon-btn" disabled={cases.busy || !held} title={held?.kept ? 'Follow the project again' : 'Keep the values of now when the project changes'} onClick={() => cases.keep(node)}>{held?.kept ? 'Release' : 'Keep'}</button>
                                    <button type="button" className="flow-icon-btn" disabled={cases.busy || !held} title="Write what differs into the project" onClick={() => cases.apply(node)}>Apply to project</button>
                                    <button type="button" className="flow-icon-btn is-danger" aria-label={`Delete ${node.name}`} title="Delete this case here, with what hangs below it" onClick={() => cases.remove(node)}>✕</button>
                                  </div>
                                ) : <div className="flow-box-actions">
                                    {plusOf(group, node)}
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
                                </div>}
                              </div>
                            );
                          })}
                          </div>
                        )
                      )}
                    </section>
                    </React.Fragment>
                  );
                })}
              </div>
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

            {selectedNode && selectedNode.kind !== 'case' && (
              <FlowNodeInspector
                flow={flow}
                node={selectedNode}
                assumptions={assumptions}
                solveChoices={cases.solveChoices}
                onClose={() => setSelectedNodeId(null)}
                onRename={(name) => commitFlow(renameNode(flow, selectedNode.id, name))}
                onChangeKind={(kind) => commitFlow(updateNodeKind(flow, selectedNode.id, kind))}
                onChangeParent={(parentId) => commitFlow(moveNode(flow, selectedNode.id, { parentId }))}
                onChangeParams={(params) => commitFlow(updateNodeParams(flow, selectedNode.id, params))}
                onChangeSideFeeds={(sf) => commitFlow(updateNodeSideFeeds(flow, selectedNode.id, sf))}
              />
            )}
        </div>
      </div>
      {adding && (
        <AddPanel
          key={adding.nodeId ?? adding.groupId} anchor={adding.anchor} all={offered} solveChoices={cases.solveChoices} solves={cases.solves} onSolves={cases.setSolves}
          onChoose={handleAdd} onClose={() => setAdding(null)}
        />
      )}
      {cases.windows}
    </ViewPanel>
  );
}
