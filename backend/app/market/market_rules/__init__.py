"""Choosing the rules: the market's (``RAGNAROK_SimMarket``) and each company's (``RAGNAROK_SimRules``, ``RAGNAROK_SimRuleValues``).

:mod:`.market_view` and :mod:`.rules_view` say what can be chosen, what is chosen and what is missing; :mod:`.market_edit` and :mod:`.rules_edit`
turn a choice into edits of the sheets. None writes: the edits go through the app's own way of editing sheets. A value that is not stated stays so.
"""
