# Tasks: server-plans (Draft — design only)

- [x] 1. The model (shared state on the plan server; local journals stay the role's home; git holds content, the
      server holds state; a person's press through the server only, no machine exceptions)
- [ ] 2. Contract checked against the plan server's service with its maintainer (the four asks in the proposal) —
      answers recorded here as verdicts per ask
- [ ] 3. Bridge questions answered by the bridge's maintainer (the three in the proposal)
- [ ] 4. Only after 2+3: spec delta + `aia plan share|sync` + mutation file (a separate change, code)

Blocked by 2 and 3 deliberately: the plugin does not write code against a service it has not read.
