import React from 'react';
import type { SectionItem } from 'app/shell/tabs/types';
import { RetirementSection } from './sections/Retirement';

/** Shown by each part that has plants which may close. The rules are one setting of the project, so every part shows all of them. */
export const retirementItem: SectionItem = { id: 'retirement', label: 'Economic retirement', render: (p) => <RetirementSection {...p} /> };
