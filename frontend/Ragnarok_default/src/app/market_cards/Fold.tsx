/** A part of a card that folds: its title, and a note that says what is in it. */
import React from 'react';

export function Fold({ title, note, open, children }: { title: string; note: string; open: boolean; children: React.ReactNode }) {
  // Open as it is first drawn; after that it is the user's, so a rule that is removed does not close it.
  const [shown, setShown] = React.useState(open);
  return (
    <details open={shown} onToggle={(e) => setShown(e.currentTarget.open)}>
      <summary className="msim-summary"><strong>{title}</strong> <span className="msim-note">{note}</span></summary>
      {children}
    </details>
  );
}
