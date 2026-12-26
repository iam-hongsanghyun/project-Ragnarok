/** Outages and maintenance of generation: generators but wind and solar, and links and processes that give electricity. */
import React from 'react';
import { PartOutages, type PartOutagesProps } from 'app/outages/PartOutages';

export const GenerationOutages = (props: PartOutagesProps) => <PartOutages part="generation" title="Outages and maintenance of generation" {...props} />;
