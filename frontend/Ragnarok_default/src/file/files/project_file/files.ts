/**
 * Strip every trailing project/data extension from a filename so export names
 * never double up (e.g. a re-imported `case.xlsx.xlsx` → `case`). Repeats so
 * stacked extensions collapse; falls back to `ragnarok` when nothing remains.
 */
export function projectBaseName(filename: string): string {
  const base = filename.replace(/(\.(xlsx|xls|nc|h5|hdf5|zip))+$/i, '').trim();
  return base || 'ragnarok';
}

export const XLSX_MEDIA_TYPE = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet';

/** Hand bytes to the browser as a download (the no-File-System-Access path). */
export function downloadBytes(bytes: ArrayBuffer, filename: string, mediaType: string): void {
  const url = URL.createObjectURL(new Blob([bytes], { type: mediaType }));
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  URL.revokeObjectURL(url);
}
