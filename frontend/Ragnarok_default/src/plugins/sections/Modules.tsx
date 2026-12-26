/**
 * External modules section: third-party tabs added from a directory or .zip
 * (a `tabmodule.json` manifest + a CommonJS entry exporting mount(el, ctx)).
 *
 * Built-in modules are always shown and have nothing to set here. This is NOT
 * the plugin manager: plugins are the SMALL extension system with its own tab;
 * a module is a whole tab.
 */
import React, { useRef, useState } from 'react';
import type { ExternalModulesApi } from 'app/shell/tabs/external/useExternalModules';
import { MANIFEST_NAME } from 'app/shell/tabs/external/api';

export interface ModulesSectionProps {
  externalModules: ExternalModulesApi;
}

export function ModulesSection({ externalModules }: ModulesSectionProps) {
  const dirInputRef = useRef<HTMLInputElement | null>(null);
  const zipInputRef = useRef<HTMLInputElement | null>(null);
  const [installError, setInstallError] = useState<string | null>(null);

  const [busy, setBusy] = useState(false);

  const handlePicked = async (files: FileList | null) => {
    if (!files || files.length === 0) return;
    setInstallError(null);
    setBusy(true);
    try {
      await externalModules.install(Array.from(files));
    } catch (err) {
      setInstallError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  const handleRemove = async (id: string, label: string) => {
    setInstallError(null);
    try {
      await externalModules.remove(id);
    } catch (err) {
      setInstallError(`Could not remove ${label}: ${err instanceof Error ? err.message : String(err)}`);
    }
  };

  return (
    <section className="constraints-workspace-section">
      <header className="constraints-workspace-section-header">
        <h3>External modules</h3>
        <p>
          Add a module from outside the app: pick its directory (or a .zip of it). The
          package needs a <code>{MANIFEST_NAME}</code> manifest and a CommonJS entry file
          exporting <code>mount(el, ctx)</code> — <code>ctx</code> carries the backend API
          base and session id, which is the same reach a native tab has: read the working
          model, submit runs, read analytics. Re-adding the same id updates it in place.
          Installed modules are stored on the <b>server</b> (<code>backend/data/modules/</code>),
          so they survive a &quot;Clear cache&quot;, an app update and a different browser.
          Small extensions (<b>plugins</b>) are managed on the Plugins tab.
        </p>
      </header>

      <div className="section-toolbar">
        <input
          ref={dirInputRef}
          type="file"
          // Non-standard but universal in Chromium/WebKit — directory picking.
          {...({ webkitdirectory: '', directory: '' } as Record<string, string>)}
          multiple
          hidden
          onChange={(e) => { void handlePicked(e.target.files); e.target.value = ''; }}
        />
        <input
          ref={zipInputRef}
          type="file"
          accept=".zip,application/zip"
          multiple
          hidden
          onChange={(e) => { void handlePicked(e.target.files); e.target.value = ''; }}
        />
        <button className="ghost-button sm" disabled={busy} onClick={() => dirInputRef.current?.click()}>
          {busy ? 'Installing…' : 'Add module from folder'}
        </button>
        <button className="ghost-button sm" disabled={busy} onClick={() => zipInputRef.current?.click()}>
          Add module from .zip
        </button>
      </div>
      {installError && <p className="settings-modules-error">{installError}</p>}

      {externalModules.installed.length === 0 ? (
        <p className="settings-modules-empty">
          {externalModules.loading ? 'Loading installed modules…' : 'No external modules installed.'}
        </p>
      ) : (
        <div className="settings-modules-list">
          {externalModules.installed.map((m) => (
            <div key={m.manifest.id} className="settings-modules-item">
              <input
                type="checkbox"
                checked={m.enabled}
                onChange={(e) => { void externalModules.setEnabled(m.manifest.id, e.target.checked); }}
                aria-label={`Enable the ${m.manifest.label} tab`}
              />
              <span className="settings-modules-text">
                <span className="settings-modules-name">
                  {m.manifest.label}
                  <span className="settings-modules-id"> · {m.manifest.id}</span>
                </span>
                <span className="settings-modules-desc">
                  {m.manifest.description || 'No description provided.'}
                </span>
              </span>
              <button
                className="ghost-button sm"
                onClick={() => { void handleRemove(m.manifest.id, m.manifest.label); }}
                title="Uninstall this module (its tab disappears; nothing else changes)"
              >
                Remove
              </button>
            </div>
          ))}
        </div>
      )}
    </section>
  );
}
