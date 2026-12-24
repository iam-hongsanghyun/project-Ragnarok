/** Outages of the network: lines, transformers and links between electric buses. */
import React from 'react';
import { PartOutages, type PartOutagesProps } from 'app/outages/PartOutages';

export const NetworkOutages = (props: PartOutagesProps) => <PartOutages part="network" title="Outages of the network" {...props} />;
