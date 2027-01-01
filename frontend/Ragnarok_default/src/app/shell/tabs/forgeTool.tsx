import React from 'react';
import { use } from 'app/register/register';
import type { SectionItem } from './types';
import { isNetworkTool, OPERATIONS, type Operation } from './forgeTools';
import type { MOVED_TOOLS } from './movedTools';

const ForgeView = use('forge.ForgeView');

/** A tool of the Forge as a section of the part it belongs to. The tools with a place of their own are in `MOVED_TOOLS`. */
export function forgeTool(tool: keyof typeof MOVED_TOOLS): SectionItem {
  return {
    id: forgeSection(tool),
    label: OPERATIONS.find((o) => o.id === tool)!.label,
    plain: true,
    needs: isNetworkTool(tool) ? ['forge.ForgeView', 'reduction.NetworkToolsView'] : ['forge.ForgeView'],
    render: (p) => <ForgeView {...p.forge} tool={tool} />,
  };
}

export const forgeSection = (tool: Operation): string => `forge:${tool}`;
