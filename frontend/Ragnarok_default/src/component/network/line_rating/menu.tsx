import React from 'react';
import { lineIcon } from 'app/components/lineIcon';
import type { FunctionMenu } from 'app/shell/tabs/types';
import { forgeTool } from 'app/shell/tabs/forgeTool';

export const menu: FunctionMenu = {
  id: 'network/line_rating',
  folder: 'component/network/line_rating',
  order: 20,
  label: 'Line rating',
  hint: 'Ratings of lines by season',
  icon: lineIcon(<path d="M3 13c3-6 11-6 14 0M10 13l3-4M3 16h14" />),
  items: [
    forgeTool('seasonalRating'),
  ],
};
