/** Stands for the map and chart packages in Jest, which cannot read their ES modules: every name is a function or component that draws nothing. */
module.exports = new Proxy({}, { get: (_, name) => (name === '__esModule' ? true : () => null) });
