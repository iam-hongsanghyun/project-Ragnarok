/** Storage keys of the frontend plug-ins that the app state treats in a way of its own (`appState.ts`); `plugins/logic/trust.ts` writes them. */
/** The installed plug-ins, manifest and code: they travel with the project. */
export const INSTALLED_KEY = 'ragnarok:fe-plugins:installed';
/** What this browser allowed to run: it never travels. */
export const TRUST_KEY = 'ragnarok:fe-plugins:trusted';
