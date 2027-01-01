/** Above a settings section: the reasons of `logic/settingProblems.ts` that are its own. Those of another section are not shown here. */
import React from 'react';
import { SECTION_OF_SETTING } from './logic/settingProblems';
import { useSettingProblems } from './useSettingProblems';

export function SettingProblemsNote({ section }: { section: string }) {
  const own = useSettingProblems().filter((p) => SECTION_OF_SETTING[p.setting] === section);
  if (own.length === 0) return null;
  return (
    <div className="setting-problems" role="status">
      {own.map((p) => <p key={p.reason}><strong>Not ready for a run.</strong> {p.reason}</p>)}
    </div>
  );
}
