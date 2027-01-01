import React from 'react';
import { lineIcon } from 'app/components/lineIcon';
import type { FunctionMenu } from 'app/shell/tabs/types';
import { ModulesSection } from './sections/Modules';
import { PluginsView } from './PluginsView';
import type { FrontendPluginHost } from './frontendPlugins';

export const menu: FunctionMenu = {
  id: 'plugins',
  folder: 'plugins',
  order: 10,
  label: 'Plugins',
  hint: 'Extensions and external modules',
  icon: lineIcon(<path d="M8 4h4v2.2a1.4 1.4 0 1 0 2.8 0V4H16v4h-1.8a1.4 1.4 0 1 0 0 2.8H16v5h-4v-1.8a1.4 1.4 0 1 0-2.8 0V16H5v-5h1.8a1.4 1.4 0 1 0 0-2.8H5V4h3Z" />),
  items: [
    { id: 'Plugins', label: 'Plugins', tab: 'Plugins', view: (app) => (
        <PluginsView
          host={app.plugins as FrontendPluginHost}
          model={app.workingModel.model}
          onBackendModelBuilt={app.pluginActions.handleBackendModelBuilt!}
          onReplaceModel={(next) => app.modelLoad.resetForNewModel(next)}
          onMergeSheets={app.pluginActions.handleMergeSheets!}
          customDsl={app.runControls.customDsl}
          onCustomDslChange={app.runControls.setCustomDsl}
          results={app.shownRun.displayResults}
        />
      ) },
    { id: 'modules', label: 'External modules', render: (p) => <ModulesSection externalModules={p.externalModules} /> },
  ],
};
