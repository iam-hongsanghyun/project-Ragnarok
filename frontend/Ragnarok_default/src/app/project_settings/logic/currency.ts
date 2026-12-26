/**
 * The project's one currency from a stored code and symbol, either of which may be missing: an agent or an old project can store
 * one of them. The same rule as the server (`backend/app/project_settings/currency.py`, `pair`): the code decides, a symbol of the
 * user's own stays, and a project that states neither shows the app default.
 */
import { CURRENCIES, SETTINGS_DEFAULTS } from 'app/constants';

export function currencyPair(statedCode?: string, statedSymbol?: string): { currencyCode: string; currencySymbol: string } {
  const code = (statedCode ?? '').trim();
  const symbol = (statedSymbol ?? '').trim();
  if (!code && !symbol) return { currencyCode: SETTINGS_DEFAULTS.currencyCode, currencySymbol: SETTINGS_DEFAULTS.currencySymbol };
  const known = CURRENCIES.filter((c) => c.symbol === symbol).map((c) => c.code);
  if (!code) return { currencyCode: known.length === 1 ? known[0] : symbol, currencySymbol: symbol };
  if (!symbol || (known.length > 0 && !known.includes(code))) {
    return { currencyCode: code, currencySymbol: CURRENCIES.find((c) => c.code === code)?.symbol ?? code };
  }
  return { currencyCode: code, currencySymbol: symbol };
}
