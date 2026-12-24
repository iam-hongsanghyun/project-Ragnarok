import React from 'react';
import type { SectionItem } from 'app/shell/tabs/types';
import { ForgeView } from './ForgeView';
import { OPERATIONS, type Operation } from './operations';
import { MOVED_TOOLS } from 'app/shell/tabs/movedTools';

/** A tool of the Forge as a section of the part it belongs to. The tools with a place of their own are in `MOVED_TOOLS`. */
export function forgeTool(tool: keyof typeof MOVED_TOOLS): SectionItem {
  return {
    id: forgeSection(tool),
    label: OPERATIONS.find((o) => o.id === tool)!.label,
    plain: true,
    render: (p) => <ForgeView {...p.forge} tool={tool} />,
  };
}

export const forgeSection = (tool: Operation): string => `forge:${tool}`;
