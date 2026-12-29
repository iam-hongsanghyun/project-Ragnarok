/**
 * Runtime capability state for the optional private Mago extension.
 *
 * Served by the backend in `GET /api/config` (`bundle.capabilities.mago`).
 * `ConfigBootstrap` calls `applyMagoCapability` once at boot. Defaults to
 * disabled so UI controls stay grayed out unless the backend explicitly
 * confirms Mago is both enabled (`RAGNAROK_ENABLE_MAGO=1`) and installed.
 */

export interface MagoCapability {
  enabled: boolean;
  installed: boolean;
  active: boolean;
  reason: string;
}

export const MAGO_DISABLED_TOOLTIP = 'Mago backend is disabled or not installed';

export const DEFAULT_MAGO_CAPABILITY: MagoCapability = {
  enabled: false,
  installed: false,
  active: false,
  reason: 'Mago backend is disabled or not installed.',
};

let currentCapability: MagoCapability = DEFAULT_MAGO_CAPABILITY;

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

/**
 * Parse and store `bundle.capabilities` (supporting both the new
 * `{ backends, mago }` object and legacy array shapes defensively).
 */
export function applyMagoCapability(capabilities: unknown): void {
  if (!isRecord(capabilities) || !isRecord(capabilities.mago)) {
    currentCapability = DEFAULT_MAGO_CAPABILITY;
    return;
  }
  const raw = capabilities.mago;
  const enabled = raw.enabled === true;
  const installed = raw.installed === true;
  const active = raw.active === true && enabled && installed;
  const reason = typeof raw.reason === 'string' && raw.reason.trim().length > 0
    ? raw.reason
    : active
      ? ''
      : DEFAULT_MAGO_CAPABILITY.reason;
  currentCapability = { enabled, installed, active, reason };
}

/** Return the active Mago capability state. */
export function getMagoCapability(): MagoCapability {
  return currentCapability;
}

/** Reset to the default disabled capability state (mainly for tests). */
export function resetMagoCapability(): void {
  currentCapability = DEFAULT_MAGO_CAPABILITY;
}

/** Format a human-readable status summary for disabled banners. */
export function magoStatusSummary(cap: MagoCapability = currentCapability): string {
  const enabledText = cap.enabled ? 'enabled' : 'disabled';
  const installedText = cap.installed ? 'installed' : 'not installed';
  const detail = cap.reason || DEFAULT_MAGO_CAPABILITY.reason;
  return `${MAGO_DISABLED_TOOLTIP} (flag: ${enabledText}, package: ${installedText}). ${detail}`;
}
