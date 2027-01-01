/** What a run solved, in words: `Grid optimisation, with Rolling horizon`. */
import type { Solved } from 'app/types';

export const solvedText = (solved: Solved): string => (solved.with.length ? `${solved.label}, with ${solved.with.join(', ')}` : solved.label);
