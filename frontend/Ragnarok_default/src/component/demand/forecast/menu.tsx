import React from 'react';
import { lineIcon } from 'app/components/lineIcon';
import type { FunctionMenu } from 'app/shell/tabs/types';
import { forgeTool } from 'app/shell/tabs/forgeTool';

export const menu: FunctionMenu = {
  id: 'demand/forecast',
  folder: 'component/demand/forecast',
  order: 10,
  label: 'Forecast',
  hint: 'Demand of a future year by growth or by its drivers',
  icon: lineIcon(<path d="M3.5 16h13M4 13l4-4 3 2 5-6M12.5 5H16v3.5" />),
  items: [
    forgeTool('forecast'),
    forgeTool('driverForecast'),
  ],
};
