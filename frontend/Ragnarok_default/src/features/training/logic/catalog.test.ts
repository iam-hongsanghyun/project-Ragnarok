import { describe, test, expect } from '@jest/globals';
import fs from 'fs';
import path from 'path';
import {
  TUTORIALS, LEVEL_ORDER, findTutorial, moduleEntryStepId, modulesWithSteps, positionInModule, resumeTarget,
  sectionOfStep, tutorialsByLevel,
} from './catalog';
import { POWER_MARKET_COURSE } from './course';

/**
 * Integrity gate on the catalog. Tutorials are authored one at a time, so these
 * pass vacuously today and start biting the moment content lands — which is the
 * point: the authoring rules in `catalog.ts` are checked here, not just stated.
 */
describe('catalog integrity', () => {
  test('tutorial ids are unique', () => {
    const ids = TUTORIALS.map((t) => t.id);
    expect(new Set(ids).size).toBe(ids.length);
  });

  test('step ids are unique within each tutorial', () => {
    for (const t of TUTORIALS) {
      const ids = t.steps.map((s) => s.id);
      expect(new Set(ids).size).toBe(ids.length);
    }
  });

  test('every tutorial declares a known level and has at least one step', () => {
    for (const t of TUTORIALS) {
      expect(LEVEL_ORDER).toContain(t.level);
      expect(t.steps.length).toBeGreaterThan(0);
    }
  });

  test('every step explains itself and says how to verify it', () => {
    // A step with no `verify` leaves the learner unable to tell a working step
    // from one that silently did nothing — the failure mode this whole feature
    // exists to avoid.
    for (const t of TUTORIALS) {
      for (const s of t.steps) {
        expect(s.explain.length).toBeGreaterThan(0);
        expect(s.verify.length).toBeGreaterThan(0);
        expect(s.title.trim()).not.toBe('');
        expect(s.where.trim()).not.toBe('');
      }
    }
  });

  test('every value the user must type carries a reason', () => {
    for (const t of TUTORIALS) {
      for (const s of t.steps) {
        for (const e of s.entries ?? []) {
          expect(e.field.trim()).not.toBe('');
          expect(e.value.trim()).not.toBe('');
          expect(e.why.trim()).not.toBe('');
        }
      }
    }
  });

  // The failure mode this guards against is pointing instead of teaching: a stop
  // that says "check the bus cell" and moves on, or a `p_nom` the learner is
  // never told means capacity. Length is a crude proxy, but it catches the thin
  // one-liners that slip in when authoring at speed.
  test('a PyPSA attribute is always given a plain-English name', () => {
    for (const t of TUTORIALS) {
      for (const s of t.steps) {
        for (const e of s.entries ?? []) {
          // `sheet.column` addresses a PyPSA attribute; `View → Control` does not.
          if (!/^[a-z_]+(-[a-z_]+)?\.[a-z_]+/.test(e.field)) continue;
          expect(e.label?.trim() || '').not.toBe('');
        }
      }
    }
  });

  test('explanations say enough to be useful', () => {
    for (const t of TUTORIALS) {
      for (const s of t.steps) {
        for (const e of s.entries ?? []) {
          expect(e.why.length).toBeGreaterThan(40);
        }
        const notes = (s.spotlights ?? []).flatMap((sp) => (sp.note !== undefined ? [sp.note] : []));
        for (const note of notes) expect(note.length).toBeGreaterThan(40);
      }
    }
  });

  // A start option whose example id is wrong loads the wrong model, or nothing,
  // and the learner has no way to tell — so the shape is checked here and the
  // ids themselves are checked against /api/examples by the backend test.
  test('every module start offers at least one model and says what it holds', () => {
    for (const t of TUTORIALS) {
      for (const s of t.steps) {
        if (!s.startOptions) continue;
        const ids = [s.startOptions.prebuiltExampleId, s.startOptions.completeExampleId].filter(Boolean);
        expect(ids.length).toBeGreaterThan(0);
        for (const id of ids) expect(String(id).trim()).not.toBe('');
        expect(s.startOptions.note.length).toBeGreaterThan(40);
      }
    }
  });

  // Every module must open with the choice, or a learner joining mid-course has
  // no way in but to rebuild everything before it.
  test('every section opens on a step that offers the start choice', () => {
    for (const t of TUTORIALS) {
      let section: string | null | undefined;
      const openers = t.steps.filter((s) => {
        const here = s.section ?? null;
        const opens = here !== section;
        section = here;
        return opens;
      });
      for (const s of openers) expect(s.startOptions).toBeDefined();
    }
  });

  test('every file the user must import names the control and the required shape', () => {
    for (const t of TUTORIALS) {
      for (const s of t.steps) {
        for (const f of s.files ?? []) {
          expect(f.what.trim()).not.toBe('');
          expect(f.via.trim()).not.toBe('');
          expect(f.requires.trim()).not.toBe('');
        }
      }
    }
  });
});

describe('lookup helpers', () => {
  test('findTutorial returns null for unknown and null ids', () => {
    expect(findTutorial(null)).toBeNull();
    expect(findTutorial('no-such-tutorial')).toBeNull();
  });

  test('findTutorial round-trips every catalog entry', () => {
    for (const t of TUTORIALS) expect(findTutorial(t.id)).toBe(t);
  });

  test('tutorialsByLevel drops empty levels and keeps teaching order', () => {
    const groups = tutorialsByLevel();
    const levels = groups.map((g) => g.level);
    expect(levels).toEqual(LEVEL_ORDER.filter((l) => levels.includes(l)));
    for (const g of groups) expect(g.items.length).toBeGreaterThan(0);
    expect(groups.reduce((n, g) => n + g.items.length, 0)).toBe(TUTORIALS.length);
  });
});

test('the course total is the sum of its modules', () => {
  // A hand-written total drifts every time a module is added — it read 29 hours
  // against modules totalling 27 before this was derived from them.
  const summed = (POWER_MARKET_COURSE.modules ?? []).reduce((t, m) => t + m.minutes, 0);
  expect(POWER_MARKET_COURSE.minutes).toBe(summed);
});

describe('course modules', () => {
  const modules = POWER_MARKET_COURSE.modules ?? [];
  const steps = POWER_MARKET_COURSE.steps;

  test('every step belongs to a declared module, and every module has steps', () => {
    // A step whose section matches no module is unreachable in the rail; a module with
    // no steps is a card that opens onto nothing. Both are silent without this.
    const declared = new Set(modules.map((m) => m.section));
    for (const s of steps) expect(declared).toContain(s.section);
    for (const m of modules) {
      expect(steps.filter((s) => s.section === m.section).length).toBeGreaterThan(0);
    }
  });

  test('modules are numbered in teaching order and their steps run in the same order', () => {
    // Adding a module is appending an entry; the "N · " prefix must say where it landed.
    modules.forEach((m, i) => expect(m.section.startsWith(`${i + 1} · `)).toBe(true));
    const sectionOrder = steps
      .map((s) => s.section as string)
      .filter((section, i, all) => i === 0 || section !== all[i - 1]);
    expect(sectionOrder).toEqual(modules.map((m) => m.section));
  });

  test('every module declares a known level and a positive duration', () => {
    for (const m of modules) {
      expect(LEVEL_ORDER).toContain(m.level);
      expect(m.minutes).toBeGreaterThan(0);
      expect(m.summary.length).toBeGreaterThan(40);
    }
  });

  // The ids a module offers must be bundled examples, or the learner gets a dead button.
  // The backend test checks that each bundled example lists; this checks the names agree.
  test('every example a module offers exists in backend/data/examples', () => {
    const examples = path.resolve(__dirname, '../../../../../../../backend/data/examples');
    for (const s of steps) {
      const ids = [s.startOptions?.prebuiltExampleId, s.startOptions?.completeExampleId].filter(Boolean) as string[];
      for (const id of ids) {
        expect(fs.existsSync(path.join(examples, id, 'project.db'))).toBe(true);
      }
    }
  });

  test('a module with no per-module checkpoint tests would be a module with unpinned numbers', () => {
    // The deep-dive modules state figures solved from their own examples; the backend
    // checkpoint file must carry a test_module_N_* for each. Read it rather than trust it.
    const file = fs.readFileSync(
      path.resolve(__dirname, '../../../../../../../backend/tests/test_training_checkpoints.py'), 'utf8');
    for (const n of [16, 17, 18, 19]) expect(file).toMatch(new RegExp(`def test_module_${n}_`));
  });
});

describe('module position and resume helpers', () => {
  const course = POWER_MARKET_COURSE;
  const mod = modulesWithSteps(course).find((m) => m.items.length >= 3)!;
  const [first, second, third] = mod.items.map((i) => i.step);

  test('positionInModule counts within the module, like the runner', () => {
    expect(positionInModule(course, third.id)).toEqual({ index: 2, count: mod.items.length });
    expect(positionInModule(course, 'no-such-step')).toBeNull();
    expect(sectionOfStep(course, third.id)).toBe(mod.module.section);
  });

  test('moduleEntryStepId resumes the stored step, else the first unticked one', () => {
    const base = { completed: [], currentStepId: null };
    expect(moduleEntryStepId(course, { ...base, currentStepId: third.id }, mod.module.section)).toBe(third.id);
    expect(moduleEntryStepId(course, { ...base, completed: [first.id] }, mod.module.section)).toBe(second.id);
    expect(moduleEntryStepId(course, base, mod.module.section)).toBe(first.id);
  });

  test('resumeTarget names the module of the current step and a part-way walkthrough stop', () => {
    const progress = { completed: [], currentStepId: third.id };
    expect(resumeTarget(course, progress)).toMatchObject({ stepId: third.id, section: mod.module.section, guideStop: 0 });
    const guided = course.steps.find((s) => (s.spotlights?.length ?? 0) >= 2)!;
    expect(guided).toBeDefined();
    expect(resumeTarget(course, { completed: [], currentStepId: guided.id, guideStop: { [guided.id]: 1 } }).guideStop).toBe(1);
    // A finished walkthrough is not resumed.
    const end = guided.spotlights!.length;
    expect(resumeTarget(course, { completed: [], currentStepId: guided.id, guideStop: { [guided.id]: end } }).guideStop).toBe(0);
  });
});
