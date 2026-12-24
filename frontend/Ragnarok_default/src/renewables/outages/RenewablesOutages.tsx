/** Maintenance of wind and solar: wind and solar generators. */
import React from 'react';
import { PartOutages, type PartOutagesProps } from 'app/outages/PartOutages';

export const RenewablesOutages = (props: PartOutagesProps) => <PartOutages part="renewables" title="Maintenance of wind and solar" {...props} />;
