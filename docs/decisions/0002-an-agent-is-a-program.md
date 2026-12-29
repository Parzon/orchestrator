# 0002. An agent is a program that is started for each request

Date: 2026-12-29

**Situation.** Many projects in several languages must answer through one voice, and new ones must be easy to add.

**Choice.** A command that reads one JSON object and prints JSON lines. It is started for each request in a process group of its own, with a time limit, and ended with everything it started. Only the commands in `agents.toml` can be started.

**Rejected.** A service with a port for every agent: faster by about 50 ms, but a dozen more things that must run, be watched and be protected. MCP: made for tools that a model calls; here code decides, and a spoken answer, a progress line and a question for the owner would each need a convention on top. Python plugins: one bad import would silence the voice.

**Cost.** Starting Python takes 40 to 60 ms for each request. An agent that must keep something in memory needs its own service behind the command.
