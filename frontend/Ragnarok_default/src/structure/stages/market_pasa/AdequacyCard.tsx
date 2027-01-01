/** Whether load can be served, by region and month: what PASA found after the yearly and the monthly decisions. */
import React from 'react';
import type { RunCardProps } from 'app/market_cards/cards';
import { RunTable } from 'app/market_cards/RunTable';

export function AdequacyCard({ run, done }: RunCardProps) {
  return (
    <>
      <p className="msim-note">
        value: MW short in the worst snapshot of the month, 0 when load can be served. asked: 1 after everybody decided, 2 after the operator was asked once more.
        limits: lines and links with nothing left to carry; blank when the whole system is short. Random outages are not counted.
      </p>
      <RunTable run={run} done={done} table="pasa" filters={['time', 'item', 'step']} columns={['step', 'asked', 'time', 'item', 'value', 'mwh', 'snapshot', 'limits']} />
    </>
  );
}
