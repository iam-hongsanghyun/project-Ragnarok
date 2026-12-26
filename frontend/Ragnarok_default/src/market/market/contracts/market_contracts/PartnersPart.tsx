/** Who would sign a PPA with whom: the price range of each pair, the contracts that are signed, and a way to keep them in the project. */
import React from 'react';
import { text } from 'market/market/rules/market_rules/ruleEdits';
import { findPartners, type Partners } from './api';
import type { Choose } from './SheetPart';

const number = (v: number | null | undefined, digits = 2) => (v === null || v === undefined ? '' : v.toLocaleString('en-US', { maximumFractionDigits: digits }));

interface PartnersPartProps { year: number | null; policy: string; choose: Choose; saved: () => Promise<unknown>; /** Changes with every edit of the sheets. */ of: unknown }

export function PartnersPart({ year, policy, choose, saved, of }: PartnersPartProps) {
  const [found, setFound] = React.useState<{ said: Partners; of: unknown } | null>(null);
  const [error, setError] = React.useState<string | null>(null);
  const [busy, setBusy] = React.useState(false);
  const [kept, setKept] = React.useState<string | null>(null);
  const find = async () => {
    setBusy(true);
    setError(null);
    setKept(null);
    try {
      await saved();
      setFound({ said: await findPartners(year, policy), of });
    } catch (e) {
      setFound(null);
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  const keep = async (said: Partners) => {
    const refused = await choose('sign', { contracts: said.signed.map((s) => s.contract) });
    setError(refused);
    if (!refused) { setKept(`${said.signed.length} contract(s) were added to the contracts.`); setFound(null); }
  };
  const said = found?.said;
  const old = !!found && found.of !== of;
  return (
    <>
      <div className="msim-row">
        <button type="button" className="ghost-button sm" disabled={busy || year === null} onClick={() => void find()}>{busy ? 'Finding partners' : `Find partners${year === null ? '' : ` in ${year}`}`}</button>
        <span className="msim-note">{policy ? `Under the policy set ${policy}.` : 'Without a policy set.'} Nothing is written until you add the contracts.</span>
      </div>
      {error && <p className="msim-error" role="alert">{error}</p>}
      {kept && <p className="msim-note" role="status">{kept}</p>}
      {said && (
        <>
          {old && <p className="msim-warning" role="status">The sheets changed after this was found. Find partners again before you add contracts.</p>}
          {said.why_none && <p className="msim-warning" role="status">{said.why_none}</p>}
          {said.pairs.length === 0 && <p className="msim-note">No pair of a seller and a buyer fits the offers in {said.year}.</p>}
          {said.pairs.length > 0 && (
            <div className="msim-scroll-x">
              <table className="msim-table" aria-label="Pairs">
                <thead><tr><th>Offer</th><th>Plant</th><th>Seller</th><th>Buyer</th><th className="num">MW</th><th className="num">MWh/year</th><th className="num">Lowest (currency/MWh)</th><th className="num">Highest (currency/MWh)</th><th>Can sign</th></tr></thead>
                <tbody>
                  {said.pairs.map((p) => (
                    <tr key={`${p.offer}/${p.plant}/${p.seller}/${p.buyer}`}>
                      <td>{p.offer}</td><td>{p.plant}</td><td>{p.seller}</td><td>{p.buyer}</td>
                      <td className="num">{p.why ? '' : number(p.mw)}</td><td className="num">{p.why ? '' : number(p.mwh, 0)}</td>
                      <td className="num" title={p.lowest?.from_need ? 'What the project needs: it loses money in the market' : 'As good as the market'}>{number(p.lowest?.price)}</td>
                      <td className="num" title={p.highest ? `Tariff ${number(p.highest.tariff)}, grid charge ${number(p.highest.grid_charge)}, other charges ${number(p.highest.other_charge)}, renewable value ${number(p.highest.renewable_value)}` : undefined}>{number(p.highest?.price)}</td>
                      <td>{[p.why || (p.fits ? 'yes' : 'no: the lowest price is above the highest'), ...p.notes].join('. ')}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          {said.signed.length > 0 && (
            <>
              <p className="msim-sub">Signed, the largest gain first</p>
              <ul className="msim-list">
                {said.signed.map((s) => <li key={text(s.contract.contract)}>{text(s.contract.contract)}: {number(Number(s.contract.price))} {text(s.contract.price_unit)}, {number(Number(s.contract.quantity))} {text(s.contract.quantity_unit)}, gain {number(s.gain, 0)} currency in the first year</li>)}
              </ul>
              <div className="msim-row"><button type="button" className="ghost-button sm" disabled={old} onClick={() => void keep(said)}>Add {said.signed.length} contract(s)</button></div>
            </>
          )}
        </>
      )}
    </>
  );
}
