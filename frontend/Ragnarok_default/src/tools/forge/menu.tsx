import React from 'react';
import { lineIcon } from 'app/components/lineIcon';
import type { FunctionMenu } from 'app/shell/tabs/types';
import { ForgeView } from './ForgeView';

export const menu: FunctionMenu = {
  id: 'tools/forge',
  folder: 'tools/forge',
  order: 20,
  label: 'Forge',
  hint: 'Round and adjust values in bulk; capacity target of a carrier',
  icon: lineIcon(<>
    <path d="M4 6h7M15 6h1M4 14h1M9 14h7" />
    <circle cx="13" cy="6" r="1.8" />
    <circle cx="7" cy="14" r="1.8" />
  </>),
  items: [
    { id: 'Forge', label: 'Forge', tab: 'Forge', view: (app) => (
        <ForgeView
          {...app.sections.forge}
        />
      ) },
  ],
};
