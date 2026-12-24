/** Where the reasons of `logic/settingProblems.ts` are shown: in the settings views and, elsewhere, as one banner. */
import React, { useState } from 'react';
import { SECTION_OF_SETTING, type SettingProblem } from './logic/settingProblems';
import { useSettingProblems } from './useSettingProblems';

const sectionOf = (problem: SettingProblem) => SECTION_OF_SETTING[problem.setting];

/** Above a settings section: its own problems in full, and a link to each other section that has one. */
export function SettingProblemsNote({ section, label, onOpen }: {
  section: string;
  label: (section: string) => string;
  onOpen: (section: string) => void;
}) {
  const problems = useSettingProblems();
  const own = problems.filter((p) => sectionOf(p) === section);
  const others = Array.from(new Set(problems.map(sectionOf).filter((s): s is string => !!s && s !== section)));
  if (own.length === 0 && others.length === 0) return null;
  return (
    <div className="setting-problems" role="status">
      {own.map((p) => <p key={p.reason}><strong>A run would refuse this setting.</strong> {p.reason}</p>)}
      {others.length > 0 && (
        <p>
          A run would {own.length > 0 ? 'also ' : ''}refuse:{' '}
          {others.map((s) => <button key={s} type="button" className="tb-btn" onClick={() => onOpen(s)}>{label(s)}</button>)}
        </p>
      )}
    </div>
  );
}

/** Outside the settings views, e.g. after a project was opened. "Later" hides it until the reasons change. */
export function SettingProblemsBanner({ onOpen }: { onOpen: (section: string) => void }) {
  const problems = useSettingProblems();
  const [hidden, setHidden] = useState('');
  const reasons = Array.from(new Set(problems.map((p) => p.reason)));
  const key = reasons.join('\n');
  if (reasons.length === 0 || hidden === key) return null;
  const target = problems.map(sectionOf).find(Boolean);
  return (
    <div className="settings-reload-banner" role="status">
      <span>
        {reasons.length === 1 ? 'A run would refuse a setting of this project: ' : `A run would refuse ${reasons.length} settings of this project: `}
        {reasons.join(' ')}
      </span>
      {target && <button type="button" className="tb-btn" onClick={() => onOpen(target)}>Show</button>}
      <button type="button" className="tb-btn tb-btn--muted" onClick={() => setHidden(key)}>Later</button>
    </div>
  );
}
