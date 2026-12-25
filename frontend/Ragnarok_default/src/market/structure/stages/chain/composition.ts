/**
 * Changes to a chain definition on the screen. What a chain can be made of comes from the backend (`ChainTables`), and so
 * does the check: nothing here decides whether a chain can run.
 */
import type { ChainDefinition, ChainLink, ChainSettings, ChainStage, ChainTables, LinkKind, SettingValue } from 'market/structure/stages/chain/api';

export const sameLink = (a: ChainLink, b: ChainLink) => a.from === b.from && a.to === b.to && a.quantity === b.quantity;

/** Every link of kind `l` between these stages; an automatic one goes to later stages only. */
const between = (stages: ChainStage[], l: LinkKind): ChainLink[] => stages.flatMap((s, i) => (s.kind !== l.from ? []
  : (l.automatic ? stages.slice(i + 1) : stages).filter((t) => l.to.includes(t.kind)).map((t) => ({ from: s.id, to: t.id, quantity: l.quantity }))));

/** The links a user can choose between these stages. */
export const possibleLinks = (stages: ChainStage[], tables: ChainTables) => tables.links.filter((l) => !l.automatic).flatMap((l) => between(stages, l));

/** The definition with other stages: automatic links follow from them, and a link that lost one of its stages goes. */
function withStages(definition: ChainDefinition, stages: ChainStage[], tables: ChainTables, added: ChainLink[] = []): ChainDefinition {
  const automatic = tables.links.filter((l) => l.automatic);
  const ids = stages.map((s) => s.id);
  return {
    ...definition, stages,
    links: [
      ...automatic.flatMap((l) => between(stages, l)),
      ...definition.links.filter((l) => !automatic.some((a) => a.quantity === l.quantity) && ids.includes(l.from) && ids.includes(l.to)),
      ...added,
    ],
  };
}

/** A new stage of `kind`, named after its label. */
function newStage(stages: ChainStage[], kind: string, tables: ChainTables): ChainStage {
  const name = (tables.kinds.find((k) => k.kind === kind)?.label ?? kind).toLowerCase();
  const taken = new Set(stages.map((s) => s.id));
  let id = name;
  for (let n = 2; taken.has(id); n += 1) id = `${name}${n}`;
  return { id, kind };
}

/** With one more stage, at the place where its kind runs, and everything it can pass or receive. */
export function addStage(definition: ChainDefinition, kind: string, tables: ChainTables): ChainDefinition {
  const rank = (k: string) => tables.kinds.findIndex((x) => x.kind === k);
  const stage = newStage(definition.stages, kind, tables);
  const later = definition.stages.findIndex((s) => rank(s.kind) > rank(kind));
  const at = later < 0 ? definition.stages.length : later;
  const stages = [...definition.stages.slice(0, at), stage, ...definition.stages.slice(at)];
  return withStages(definition, stages, tables, possibleLinks(stages, tables).filter((l) => l.from === stage.id || l.to === stage.id));
}

export const withoutStages = (definition: ChainDefinition, gone: (stage: ChainStage) => boolean, tables: ChainTables) => (
  withStages(definition, definition.stages.filter((s) => !gone(s)), tables)
);

/** One place earlier (-1) or later (1). */
export function moveStage(definition: ChainDefinition, index: number, by: -1 | 1, tables: ChainTables): ChainDefinition {
  const stages = [...definition.stages];
  [stages[index], stages[index + by]] = [stages[index + by], stages[index]];
  return withStages(definition, stages, tables);
}

/** Another kind in the same place: a new stage, with the settings and links of the new kind. */
export function changeKind(definition: ChainDefinition, index: number, kind: string, tables: ChainTables): ChainDefinition {
  const others = definition.stages.filter((_, i) => i !== index);
  const stage = newStage(others, kind, tables);
  const stages = definition.stages.map((s, i) => (i === index ? stage : s));
  return withStages({ ...definition, links: definition.links.filter((l) => l.from !== definition.stages[index].id && l.to !== definition.stages[index].id) },
    stages, tables, possibleLinks(stages, tables).filter((l) => l.from === stage.id || l.to === stage.id));
}

/** The stage's own value of a setting; null = the project's. What only acted with the old value goes with it. */
export function withSetting(
  definition: ChainDefinition, id: string, key: string, value: SettingValue | null, tables: ChainTables, stated: ChainSettings,
): ChainDefinition {
  return {
    ...definition,
    stages: definition.stages.map((stage) => {
      if (stage.id !== id) return stage;
      const specs = tables.kinds.find((k) => k.kind === stage.kind)?.settings ?? [];
      const now = value ?? stated[key] ?? specs.find((s) => s.key === key)?.startingValue;
      const unused = specs.filter((s) => s.onlyWith && s.onlyWith[0] === key && s.onlyWith[1] !== now).map((s) => s.key);
      const kept = Object.fromEntries(Object.entries(stage.settings ?? {}).filter(([k]) => k !== key && !unused.includes(k)));
      return { ...stage, settings: value === null ? kept : { ...kept, [key]: value } };
    }),
  };
}

/** With this link in place of the one between the same stages; `null` = it does not pass. */
export const withLink = (definition: ChainDefinition, at: ChainLink, link: ChainLink | null): ChainDefinition => ({
  ...definition, links: [...definition.links.filter((l) => !sameLink(l, at)), ...(link ? [link] : [])],
});

