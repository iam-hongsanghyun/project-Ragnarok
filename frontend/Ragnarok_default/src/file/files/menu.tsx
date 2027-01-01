import React from 'react';
import { lineIcon } from 'app/components/lineIcon';
import type { FunctionMenu } from 'app/shell/tabs/types';
import { FilesPage } from './FilesPage';

export const menu: FunctionMenu = {
  id: 'model/files',
  folder: 'file/files',
  order: 10,
  label: 'Files',
  hint: 'Open, save, import and export the project and PyPSA files',
  icon: lineIcon(<path d="M3.5 6V15.5h13V7.5H10L8.5 5h-5Z" />),
  items: [
    { id: 'files', label: 'Files', plain: true, render: (p) => <FilesPage {...p.files} /> },
  ],
};
