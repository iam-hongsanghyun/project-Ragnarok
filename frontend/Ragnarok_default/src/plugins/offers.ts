/** What this function offers to the others (docs/screen-register.md). */
import { trustPluginsInstalledHere } from './logic/trust';

export { useFrontendPlugins } from './frontendPlugins';
export { usePluginModelActions } from './usePluginModelActions';
export { usePluginStorageNotice } from './usePluginStorageNotice';

export const beforeStart = [trustPluginsInstalledHere];
