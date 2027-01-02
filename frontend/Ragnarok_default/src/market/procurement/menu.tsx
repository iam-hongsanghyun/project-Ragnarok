import React from 'react';
import { lineIcon } from 'app/components/lineIcon';
import type { FunctionMenu } from 'app/shell/tabs/types';
import { ComparedRuns } from './sections/Comparison';
import { EquipmentSection } from './sections/Equipment';
import { OffersSection } from './sections/Offers';
import { PriceLoopSection } from './sections/PriceLoop';
import { ProgramsSection } from './sections/Programs';
import { ResultSection } from './sections/Result';
import { RiskSection } from './sections/Risk';
import { SiteSection } from './sections/Site';
import { TargetSection } from './sections/Target';
import { TariffsSection } from './sections/Tariffs';

export const menu: FunctionMenu = {
  id: 'market/procurement',
  folder: 'market/procurement',
  order: 10,
  label: 'Procurement',
  hint: 'What one buyer should sign: its site, own equipment, offers, tariff, renewable target, programs, bill and risk',
  icon: lineIcon(<path d="M4 8h12l-1 8.5H5ZM7.5 8V5.5a2.5 2.5 0 0 1 5 0V8M8 12h4" />),
  ComparedRuns,
  items: [
    { id: 'procurementSite', label: 'Site', render: (p) => <SiteSection {...p} /> },
    { id: 'procurementEquipment', label: 'DER', render: (p) => <EquipmentSection {...p} /> },
    { id: 'procurementOffers', label: 'Offers', render: (p) => <OffersSection {...p} /> },
    { id: 'procurementTariffs', label: 'Tariffs', render: (p) => <TariffsSection {...p} /> },
    { id: 'procurementTarget', label: 'Target', render: (p) => <TargetSection {...p} /> },
    { id: 'procurementPrograms', label: 'Programs', render: (p) => <ProgramsSection {...p} /> },
    { id: 'procurementRisk', label: 'Risk', render: (p) => <RiskSection {...p} /> },
    { id: 'procurementLoop', label: 'Price loop', render: (p) => <PriceLoopSection {...p} /> },
    { id: 'procurementResult', label: 'Result', render: (p) => <ResultSection {...p} /> },
  ],
};
