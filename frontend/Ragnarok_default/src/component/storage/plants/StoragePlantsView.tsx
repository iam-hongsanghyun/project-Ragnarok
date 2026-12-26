/** StoragePlantsView — the composite builder opened from Storage: the storage types (BESS, pumped hydro). */
import React from 'react';
import { CompositesView, type CompositesHostProps } from 'app/composites/CompositesView';

export function StoragePlantsView(props: CompositesHostProps) {
  return <CompositesView {...props} part="storage" />;
}
