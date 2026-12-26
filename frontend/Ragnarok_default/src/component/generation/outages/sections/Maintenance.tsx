/** Generation / Outages: let a linear run solve units that carry maintenance windows. */
import React from 'react';
import { RelaxMaintenancePanel } from '../RelaxMaintenancePanel';

export interface MaintenanceSectionProps {
  /** Visible workbook steps read and write the session: push the working model first, pull it back after. */
  onSessionSync?: () => Promise<void>;
  onSessionReload?: () => Promise<void>;
}

export function MaintenanceSection({ onSessionSync, onSessionReload }: MaintenanceSectionProps) {
  return (
    <section className="constraints-workspace-section">
      <header className="constraints-workspace-section-header">
        <h3>Relax maintenance (Force LP companion)</h3>
        <p>
          Force LP and linearised unit commitment are refused for units that carry maintenance windows. This visible step sets
          maintainable to false on those generators, links and processes. Preview lists the rows; nothing is written until you apply.
        </p>
      </header>
      {onSessionSync && onSessionReload && <RelaxMaintenancePanel onSessionSync={onSessionSync} onSessionReload={onSessionReload} />}
    </section>
  );
}
