# Power pack

The design that was in this document (choosing mago as the engine instead of PyPSA to run the whole market) was dropped. On 2026-12-23 that engine was removed as well.
Current design: [market-exchange.md](market-exchange.md). mago makes only the actors' decisions, PyPSA does the dispatch, and Ragnarok holds the numbers.
