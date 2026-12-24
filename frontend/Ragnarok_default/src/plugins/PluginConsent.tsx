/** Shown in place of a frontend plug-in whose code this browser was not allowed to run yet (see `logic/trust.ts`). */
import React from 'react';
import type { InstalledPlugin } from './logic/types';

export function PluginConsent({ plugin, onAllow }: { plugin: InstalledPlugin; onAllow: () => void }) {
  const files = Object.keys(plugin.files ?? {}).sort();
  return (
    <section className="constraints-workspace-section">
      <header className="constraints-workspace-section-header">
        <h3>{plugin.name}{plugin.version ? ` · v${plugin.version}` : ''}</h3>
        {plugin.description && <p>{plugin.description}</p>}
      </header>
      <p className="sg-setting-hint">
        This plug-in came with the project or was added by an agent. Its JavaScript has not run. Once allowed, it can read
        and change everything in this app, so allow it only when you trust where it comes from.
      </p>
      {files.map((name) => (
        <details key={name}>
          <summary>{name}</summary>
          <pre className="plugin-server-entry">{plugin.files[name]}</pre>
        </details>
      ))}
      <div className="sg-setting-row">
        <button type="button" className="tb-btn" onClick={onAllow}>Allow this plug-in to run</button>
      </div>
    </section>
  );
}
