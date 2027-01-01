/** The mark beside an input that differs from the project, with the way back to the value of the project. */
import React from 'react';

export function TakeBack({ label, was, onBack }: { label: string; was: string; onBack: () => void }) {
  return (
    <span className="case-mark" data-case-mark={label}>
      <span>Project: {was.trim() || 'blank'}</span>
      <button type="button" className="case-mark__back" aria-label={`Take back ${label}`} title="Take the value of the project again" onClick={(e) => { e.preventDefault(); onBack(); }}>Take back</button>
    </span>
  );
}
