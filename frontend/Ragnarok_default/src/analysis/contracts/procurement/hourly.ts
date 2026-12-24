/** A series by snapshot as an hourly one: a snapshot that stands for 2 h (`runMeta.snapshotWeights`) gives two hours.
 *  `null` where a snapshot does not stand for whole hours. */
export function hourly(values: number[], hours: number[]): number[] | null {
  const whole = values.map((_, i) => Math.round(hours[i] ?? 1));
  if (whole.some((h, i) => Math.abs((hours[i] ?? 1) - h) > 1e-6)) return null;
  return values.flatMap((v, i) => new Array<number>(whole[i]).fill(v));
}
