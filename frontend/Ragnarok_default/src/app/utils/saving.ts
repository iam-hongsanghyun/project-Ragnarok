/** The edits of the actor market's sheets that are still on their way to the server, whichever page made them: a check or a run waits for them. */
export const saving: { current: Promise<unknown> } = { current: Promise.resolve() };
