/** Where the expansion of each part is: its function in the menu, the item there and the name. For buttons on other screens that lead there. */
export const EXPANSION_PLACES = [
  { fn: 'generation/expansion', item: 'generationExpansion', label: 'Component → Generation → Expansion' },
  { fn: 'renewables/expansion', item: 'renewablesExpansion', label: 'Component → Renewables → Expansion' },
  { fn: 'storage/expansion', item: 'storageExpansion', label: 'Component → Storage → Expansion' },
  { fn: 'network/expansion', item: 'networkExpansion', label: 'Component → Network → Expansion' },
] as const;
export type ExpansionFunction = typeof EXPANSION_PLACES[number]['fn'];
