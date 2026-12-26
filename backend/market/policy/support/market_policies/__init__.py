"""Making policy sets (``RAGNAROK_SimPolicies``).

:mod:`.view` says which instruments there are, what a set holds, and which row holds for each candidate project, by the rules of
:mod:`backend.market.market.companies.project_finance.inputs`; :mod:`.edit` turns a choice into edits of the sheet. Neither writes: the edits go through the app's own way of
editing sheets. A value that is not stated stays so.
"""
