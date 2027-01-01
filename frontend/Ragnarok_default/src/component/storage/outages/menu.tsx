import React from 'react';
import { lineIcon } from 'app/components/lineIcon';
import type { FunctionMenu } from 'app/shell/tabs/types';
import { outagesItem } from 'app/outages/menuItem';
import { StorageOutages } from './StorageOutages';

export const menu: FunctionMenu = {
  id: 'storage/outages',
  folder: 'component/storage/outages',
  order: 20,
  label: 'Outages',
  hint: 'Outages and maintenance of storage, and the dates',
  icon: lineIcon(<path d="M12.5 4a4 4 0 0 0-4.6 5.4L4 13.3 6.7 16l3.9-3.9A4 4 0 0 0 16 7.5l-2.4 1.6-2-2Z" />),
  items: [
    outagesItem('storageOutages', 'Outages and maintenance of storage', StorageOutages),
  ],
};
