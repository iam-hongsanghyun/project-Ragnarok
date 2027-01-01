/** The list of what a run can solve (`backend/run/scenarios/run_choices.py`). Reading it changes nothing. */
import { API_BASE } from 'app/constants';
import { DEFAULT_SESSION_ID } from 'app/session/api/session';
import { refusalText } from 'app/utils/postJson';
import type { RunChoiceList } from 'app/run_settings/logic/runChoice';

/** Without `solve` and `chosen`: what the project has on. */
export async function getRunChoices(solve?: string, chosen?: readonly string[]): Promise<RunChoiceList> {
  const query = new URLSearchParams({ session_id: DEFAULT_SESSION_ID });
  if (solve) query.set('solve', solve);
  if (chosen) (chosen.length ? chosen : ['']).forEach((id) => query.append('with', id)); // a single blank = none
  const resp = await fetch(`${API_BASE}/api/session/run-choices?${query}`);
  if (!resp.ok) throw new Error(await refusalText(resp, `The list of run choices could not be read (HTTP ${resp.status}).`));
  return resp.json() as Promise<RunChoiceList>;
}
