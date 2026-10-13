# Frozen v1 task collections

The public collections contain only contract-valid Task objects. The smoke
collection has 30 tasks (five per family), including `swap-demo-001`. The dev
collection has 100 tasks: set 15, add 20, copy 15, swap 15, combined 15, and
restricted 20. Both use seed 42. Canonical initial/goal/allowed_ops content is
unique across both collections.

`private/generation.jsonl` retains generation actions and resulting states for
offline auditing. The public Task schema rejects these extra fields. This is a
trusted research-script boundary, not a sandbox against malicious Python code.
Decision requests contain only the public Task.

Restricted tasks start at zero, permit only ADD, target one coordinate at
plus or minus 5, 6, 7, or 8, and preserve the other three. The dev collection
uses the first 20 `(index, target)` pairs in lexicographic order. Smoke uses the
next five pairs. An ADD changes its target coordinate by at most two, so the
numeric lower bound is `ceil(abs(target)/2)`. A bounded search over the target
coordinate verifies the matching shortest length of three or four actions.
Because ADD cannot transfer values, other-coordinate changes cannot shorten
these solutions.

Combined tasks retain mixed generation trajectories, but allow SET and are
pipeline checks rather than evidence of long-term planning difficulty. Only
restricted tasks claim a proven minimum length. Exact BFS uses the configured
evaluation limit and may exhaust its budget before finding a solution.

`manifest.json` records family counts, normalized collection digests, the source
base commit, and the generator's exact source digest. The source digest also
identifies generation code that has not yet been committed when a collection is
first frozen. Existing different bytes are never overwritten by the generator;
dataset changes require a new output directory and dataset version.
