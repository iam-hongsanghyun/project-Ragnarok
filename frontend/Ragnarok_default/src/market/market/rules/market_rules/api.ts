/** Choosing the rules of the market: `/api/market/rules` (backend/market/market/rules/market_routes.py). Nothing is written there. */
import { API_BASE } from 'app/constants';
import { DEFAULT_SESSION_ID } from 'app/session/api/session';
import { answer } from 'app/market_cards/api';

/** A name `RAGNAROK_SimMarket` may hold (backend/app/exchange/market_names.json). */
export interface MarketName {
  name: string;
  group: string;
  kind: 'choice' | 'yesno' | 'number' | 'whole' | 'text';
  unit: string;
  about: string;
  /** `yes`: no run starts without it. */
  need?: string;
  /** When else it must be stated. */
  when?: string;
  /** What holds without a row. */
  unstated?: string;
  choices?: { value: string; about: string }[];
  least?: number;
  most?: number;
  above?: number;
  below?: number;
  from?: 'actors' | 'bus_columns' | 'carriers';
  many?: boolean;
  /** Of a reserve item: whether a named product has it too, or only a named product has it. */
  product?: 'only' | 'never';
}
export interface MarketNames { groups: { group: string; title: string }[]; names: MarketName[] }

export const getMarketNames = () => fetch(`${API_BASE}/api/market/rules?session_id=${encodeURIComponent(DEFAULT_SESSION_ID)}`).then((r) => answer<MarketNames>(r));
