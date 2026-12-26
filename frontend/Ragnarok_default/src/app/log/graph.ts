/** Where the points of a tree stand in its graph: the newest on top, one lane per branch. */
import type { LogPoint, LogTree } from './api';

export interface PointFilter { find: string; /** Days, `YYYY-MM-DD`; blank: no limit. */ since: string; until: string }

export interface GraphRow { point: LogPoint | null; id: number; lane: number }
export interface GraphLine { from: { row: number; lane: number }; to: { row: number; lane: number }; acts: boolean }

const day = (time: string) => {
  const at = new Date(time);
  return Number.isNaN(at.getTime()) ? '' : [at.getFullYear(), String(at.getMonth() + 1).padStart(2, '0'), String(at.getDate()).padStart(2, '0')].join('-');
};

export function matches(point: LogPoint, { find, since, until }: PointFilter): boolean {
  const on = day(point.time);
  return `${point.text} ${point.kind} ${point.source} ${point.actor}`.toLowerCase().includes(find.trim().toLowerCase()) && (!since || (on !== '' && on >= since)) && (!until || (on !== '' && on <= until));
}

/** The rows and lines of the points that the filter leaves, and always the present point. A line leads to the nearest earlier point that is shown; the last row is the start. */
export function graphOf(tree: LogTree, filter: PointFilter): { rows: GraphRow[]; lines: GraphLine[]; lanes: number } {
  const lane = new Map(tree.branches.map((b, i) => [b.id, i]));
  const parents = new Map(tree.points.map((p) => [p.id, p.parent]));
  const rows: GraphRow[] = [
    ...tree.points.filter((p) => p.id === tree.here || matches(p, filter)).sort((a, b) => b.id - a.id).map((p) => ({ point: p, id: p.id, lane: lane.get(p.branch) ?? 0 })),
    { point: null, id: 0, lane: 0 },
  ];
  const place = new Map(rows.map((r, i) => [r.id, i]));
  const lines = rows.flatMap((r, row) => {
    if (!r.point) return [];
    let to = r.point.parent;
    while (!place.has(to)) to = parents.get(to) ?? 0;
    const at = place.get(to) as number;
    return [{ from: { row, lane: r.lane }, to: { row: at, lane: rows[at].lane }, acts: r.point.acts }];
  });
  return { rows, lines, lanes: Math.max(1, tree.branches.length) };
}
