/** The types of what the app and several functions take by name, so that no file has to import the folder behind it. */
import type React from 'react';
import type { Offered } from './register';

export type OpenRun = ReturnType<Offered<'history.useOpenRun'>>;
export type RunQueue = ReturnType<Offered<'queue.useRunQueue'>>;
export type RunSubmit = ReturnType<Offered<'queue.useRunSubmit'>>;
export type RunBox = ReturnType<Offered<'queue.useRunBox'>>;
export type FileToolbarProps = React.ComponentProps<Offered<'files.FileToolbar'>>;
export type ForgeViewProps = React.ComponentProps<Offered<'forge.ForgeView'>>;
export type QueueViewProps = React.ComponentProps<Offered<'queue.QueueView'>>;
export type NetworkToolsProps = React.ComponentProps<Offered<'reduction.NetworkToolsView'>>;
export type TemporalOptions = Parameters<Offered<'time.postTemporalCluster'>>[0];
export type TemporalResult = Awaited<ReturnType<Offered<'time.postTemporalCluster'>>>;
