/** Model / Files: the file row of the Model view on a page of its own. */
import React from 'react';
import { useExperimentalSwitch } from 'app/project_settings/ExperimentalSwitch';
import { ViewPanel } from 'app/components/primitives';
import { FileToolbar, type FileToolbarProps } from './project_file/FileToolbar';

export function FilesPage(props: FileToolbarProps) {
  const experimentalOn = useExperimentalSwitch();
  return (
    <ViewPanel name="files">
      <FileToolbar {...props} />
      <div className="settings-section-main">
        <section className="constraints-workspace-section">
          <header className="constraints-workspace-section-header">
            <h3>Files of the project</h3>
            <p>The same row is above the tables in Model, Editor.</p>
          </header>
          <p className="sg-setting-hint"><b>Open, Save, Save As</b>: the workbook of the model.</p>
          <p className="sg-setting-hint"><b>Import Project, Export Project, Save Project File</b>: the model with every setting; an exported project also holds the solved results.</p>
          <p className="sg-setting-hint"><b>Master</b>: a model of several years, and a model derived from it.</p>
          <p className="sg-setting-hint"><b>More formats</b>: CSV folder, netCDF, HDF5, PyPSA, MATPOWER and pandapower files{experimentalOn && ', Flow (.flow.json)'}, and an empty project template.</p>
        </section>
      </div>
    </ViewPanel>
  );
}
