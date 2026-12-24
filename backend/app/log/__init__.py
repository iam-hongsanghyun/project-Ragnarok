r"""The log of what was applied to the model: original values are kept, and the values of the model are always computed from them.

A function that changes many values at once writes one entry here instead of overwriting the values. An entry says what was done (kind, sheet, column,
parameters), to which rows and when. It stands in the log of one function, the part of the system its rows belong to (:mod:`.parts`), and it can be taken
out again: the values are then computed from the original with the entries that remain. Applying the same operation again replaces its earlier entry, so
x 2 and then x 4 is x 4 of the original.

Algorithm:
    A cell is a value of a static sheet, or the whole series of an asset. $o$ is its original, $e_1 < \dots < e_n$ are the entries that act on it, by
    their number, which is their order in time, and $f_e$ is what an entry does with its amount $a_e$ for this cell:

    $$ v = (f_{e_n} \circ \dots \circ f_{e_1})(o) $$

    $$ \text{set: } f(v) = a \qquad \text{multiply: } f(v) = a\,v \qquad \text{add: } f(v) = v + a $$

    $$ \text{add energy: } f(v_t) = v_t\,\frac{E + a}{E} \;\; (E > 0), \qquad f(v_t) = v_t + \frac{a}{k\,\Delta t} \;\; (E = 0), \qquad E = \sum_t v_t\,\Delta t $$

    ASCII: v = f_n(...f_2(f_1(o))); set: a; multiply: a*v; add: v + a; add energy: v*(E + a)/E, or v + a/(k*dt) where E = 0; E = sum(v*dt).

    Symbols: v value of the cell and o its original, in the unit of the column; a amount of the entry for this cell [set, add: unit of the column;
    multiply: 1; add energy: MWh]; E energy of the series [MWh]; k number of values in the series [1]; dt length of a snapshot [h].

    replace: the entries of the same kind on the cell are taken out first, then the new one is put at the end. add: the earlier ones stay, so both act.
    The first original o is kept for good: no entry added, replaced or taken out changes or drops it. A value that is found changed was typed by hand, or
    written by a function that keeps no log, after the last entry m. It counts as the original of the cell from then on and the entries up to m no longer act
    on it. It stands over o, not in its place, so it can be taken back. Where only some hours of a series were changed, this holds for these hours:

    $$ v_t = (f_{e_n} \circ \dots \circ f_{e_{m+1}})(\text{typed}_t) $$

    ASCII: v_t = f_n(...f_(m+1)(typed_t)).

Files: :mod:`.kinds` what an entry does; :mod:`.book` originals and entries, without input or output; :mod:`.store` a book of a session, read and written;
:mod:`.parts` which function a row belongs to; :mod:`.routes`. This folder imports no part of the system: the parts register (``<part>/log/hooks.py``).
"""
