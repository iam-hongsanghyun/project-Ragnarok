/** Outages and maintenance of storage: storage units, stores and the links that charge and discharge them. */
import React from 'react';
import { PartOutages, type PartOutagesProps } from 'app/outages/PartOutages';

export const StorageOutages = (props: PartOutagesProps) => <PartOutages part="storage" title="Outages and maintenance of storage" {...props} />;
