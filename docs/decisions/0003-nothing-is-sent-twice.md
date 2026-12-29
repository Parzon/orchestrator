# 0003. After a crash nothing is sent twice

Date: 2026-12-29

**Situation.** This server loses power. A request may have been in any stage.

**Choice.** Each turn is one file, written whole before the next step is taken. At the start: what had not reached an agent goes on; work that had begun is `lost` and the owner hears so in one sentence; an action the owner had agreed to is `unknown` ("I do not know whether it was done"). An answer that was ready but not played becomes news. Nothing is given to an agent again by itself.

**Rejected.** Running interrupted work again (the first plan, also with a flag "harmless to repeat"): nobody can promise for a dozen agents that half of the work is harmless, and a wrong promise unlocks a door twice. The idea and the word `unknown` come from TapQ (`Reconcile.swift`) and Hermes Live Voice, see the research notes 1 to 4. An append-only journal as in TapQ: one file for each turn gives the same and can be read by a person.

**Cost.** After a power cut the owner has to ask again.
