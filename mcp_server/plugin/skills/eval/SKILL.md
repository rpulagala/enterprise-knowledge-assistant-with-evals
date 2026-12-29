---
name: eval
description: Start an evaluation of the live assistant version on the dev queries, with a ceiling in dollars
argument-hint: dev [ceiling in dollars]
disable-model-invocation: true
---

Start an evaluation of the live assistant version with the run_eval tool of the fernhollow server.
The person typed: $ARGUMENTS

1. This command only runs the dev queries. If the person typed another split, say so and stop.
2. Call run_eval with split dev and without confirm, to get the estimated cost.
3. If the person typed a ceiling and the estimate fits, call run_eval again with split dev, their ceiling as max_cost_usd and confirm true.
   If they typed none, or the estimate does not fit, show the estimate and ask for a ceiling. Never choose one yourself.
4. Give the run number, and say if the stand-in is on.
