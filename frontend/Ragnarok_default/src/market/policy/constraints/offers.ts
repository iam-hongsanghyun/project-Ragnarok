/** What this function offers to the others (docs/screen-register.md). */
import type { ModelSetting } from 'app/run_settings/logic/modelSettings';
import { readCustomDslFromModel, writeCustomDslToModel } from './logic/custom';

export const modelSettings: readonly ModelSetting[] = [{ key: 'customDsl', read: readCustomDslFromModel, write: writeCustomDslToModel }];
