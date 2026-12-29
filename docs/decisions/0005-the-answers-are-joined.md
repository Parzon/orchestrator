# 0005. Several answers are joined by code, not rewritten by the model

Date: 2026-12-29

**Situation.** "Is the server okay and what is in the briefing" gives two answers that must become one.

**Choice.** They follow each other, the one that is ready first goes first, each with one or two spoken sentences. Every agent answers in whole sentences that name what they are about. When one agent needs the result of another, the decision says so with `{1}` and code puts the result there.

**Rejected.** A second model call that words one answer: it reads better, but costs one to several seconds, more when the model is busy, and could claim that something was done which was not. A claim of success is only spoken when it is an agent's own reply.

**Cost.** No conclusion is drawn across answers ("the machine is hot because of the queue").
