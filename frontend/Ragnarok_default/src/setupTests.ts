/**
 * Jest setup — primes the live-binding constants under
 * `app/constants/` with the captured fixtures BEFORE any test file's
 * module body runs.
 *
 * Production-time code path:
 *
 *   index.tsx → <ConfigBootstrap> → GET /api/config → applyConfigBundle
 *                                                  → applyStandardTypesBundle
 *
 * In Jest there is no backend, so the same setters are called here with
 * checked-in fixture data instead. See
 * `app/constants/__fixtures__/README.md` for how to refresh.
 */
import { MessageChannel as NodeMessageChannel } from 'node:worker_threads';
import { TextDecoder as NodeTextDecoder, TextEncoder as NodeTextEncoder } from 'node:util';
import schemaFixture from 'app/constants/__fixtures__/pypsa_schema.fixture.json';
import standardTypesFixture from 'app/constants/__fixtures__/pypsa_standard_types.fixture.json';

if (typeof globalThis.MessageChannel === 'undefined') {
  (globalThis as Record<string, unknown>).MessageChannel = NodeMessageChannel;
}
if (typeof globalThis.TextEncoder === 'undefined') {
  (globalThis as Record<string, unknown>).TextEncoder = NodeTextEncoder;
}
if (typeof globalThis.TextDecoder === 'undefined') {
  (globalThis as Record<string, unknown>).TextDecoder = NodeTextDecoder;
}

import { applyConfigBundle } from 'app/constants/pypsa_schema';
import { applyStandardTypesBundle } from 'app/constants/pypsa_standard_types';

applyConfigBundle(
  // The fixture shape matches the PypsaSchemaFile contract; we cast
  // because the JSON import is typed broadly.
  schemaFixture as unknown as Parameters<typeof applyConfigBundle>[0],
  // network_import_policy isn't in the schema fixture — load tests that
  // need it can override; default to empty.
  { fields: [] },
);
applyStandardTypesBundle(
  standardTypesFixture as unknown as Parameters<typeof applyStandardTypesBundle>[0],
);

// What one function takes of another by name (app/register/register.ts): a test loads only the folders it asks for.
import { setSource } from 'app/register/register';
import FOLDERS from 'app/register/folders.json';

setSource({
  units: () => Object.keys(FOLDERS),
  load: (unit) => (unit in FOLDERS ? require(`${(FOLDERS as Record<string, string>)[unit]}/offers`) : undefined),
});
