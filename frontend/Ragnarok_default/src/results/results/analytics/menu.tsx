import React from 'react';
import { lineIcon } from 'app/components/lineIcon';
import type { FunctionMenu } from 'app/shell/tabs/types';
import { AnalyticsView } from './AnalyticsView';

export const menu: FunctionMenu = {
  id: 'results/analytics',
  folder: 'results/results/analytics',
  order: 20,
  label: 'Analytics',
  hint: 'Results dashboard, validation and comparison',
  icon: lineIcon(<>
    <path d="M4 16V4" />
    <path d="M4 16h12" />
    <rect x="6.5" y="10" width="2.4" height="4" />
    <rect x="10.3" y="7" width="2.4" height="7" />
    <rect x="14.1" y="11.5" width="2.4" height="2.5" />
  </>),
  items: [
    { id: 'Analytics', label: 'Analytics', tab: 'Analytics', view: (app) => (
        <AnalyticsView
          analyticsSubTab={app.shownRun.analyticsSubTab}
          onAnalyticsSubTabChange={app.shownRun.setAnalyticsSubTab}
          validateResult={app.shownRun.validateResult}
          modelIssues={app.modelIssues}
          onValidate={() => app.runBox.openBox({ dryRun: true })}
          onRun={() => app.runBox.openBox({ dryRun: false })}
          onSessionSync={app.workingModel.handleSessionSync}
          onNavigateToTable={app.openRow}
          displayResults={app.shownRun.displayResults}
          filename={app.scenarios.filename}
          model={app.shownRun.analyticsModel}
          bounds={app.shownRun.analyticsBounds}
          busIndex={app.shownRun.analyticsBusIndex}
          analyticsFocus={app.shownRun.analyticsFocus}
          setAnalyticsFocus={app.shownRun.setAnalyticsFocus}
          chartSections={app.shownRun.chartSections}
          setChartSections={app.shownRun.setChartSections}
          dispatchRows={app.shownRun.systemDispatchRows}
          dispatchSeries={app.shownRun.systemDispatchSeries}
          storageRows={app.shownRun.storageRows}
          currencySymbol={app.settings.currencySymbol}
          pathwayConfig={app.runControls.pathwayConfig}
          onSelectedPeriodChange={(period) => app.runControls.setPathwayConfig((current) => ({ ...current, selectedPeriod: period }))}
          onNeedSeries={app.shownRun.setNeededRunWindows}
          onNeedAssets={app.shownRun.setNeededAssetKinds}
          periodStatus={app.shownRun.periodStatus}
          backendRuns={app.storedRuns.backendRuns}
          activeRunName={app.shownRun.activeRunName}
        />
      ) },
  ],
};
