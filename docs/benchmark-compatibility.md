# Local model compatibility experiments

The compatibility experiment replays a public development prompt through a loopback OpenAI-compatible chat endpoint. The replay holds the message bytes, template, seed, temperature, and source snapshot fixed. Its four output caps are 512, 1024, 2048, and 4096. A completed JSON object is checked separately for schema and repository scope.

The tracked `evaluation.compact_planning` module is an experimental adapter. It changes the planning response contract to one step and one typed evidence read, then converts the parsed object into the existing repository plan. The normal harness validates repository paths and uses its usual patch, verification, repair, and budget machinery. The adapter has no access to the reference patch or official test artifacts.

The local experiment compares one-shot generation, a bounded search/read/edit/test loop, and the unchanged full Harness. All use the same pinned repository, public issue inputs, write permissions, per-arm budgets, and test image. One-shot generation intentionally permits one model call. Public tests give developer feedback. SWE-bench grading runs separately against the original frozen instance.

Use `python -m evaluation.compatibility_metrics RUN_DIRECTORY` to aggregate a local A/B/C result. It reads the existing attempt trajectories and optional official aggregate receipts. Unknown usage stays separate from known input and output. A missing prediction or official receipt leaves the official outcome unavailable.

The local orchestration and raw run evidence ship in the compatibility handoff package. The package contains the English README, architecture and a local CLI transcript. Hosted CI, repository publication and remote-clone verification require project distribution authorization.
