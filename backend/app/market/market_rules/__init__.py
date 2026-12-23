"""Choosing the rules: the market's (``RAGNAROK_SimMarket``) and each company's (``RAGNAROK_SimRules``, ``RAGNAROK_SimRuleValues``).

:mod:`.view` says what can be chosen, what is chosen and what is missing; :mod:`.edit` turns a choice into edits of the sheets. Neither writes:
the edits go through the app's own way of editing sheets. A value that is not stated stays so.
"""
