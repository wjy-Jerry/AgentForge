# AgentForge effectiveness candidate

This candidate retains the pinned Python workflow and the independent SDK. The evaluation matrix compares the existing Native and LangGraph dispatchers on the same repository handlers. The standalone native tool protocol remains a separate adapter.

## Offline and live entry points

From the checkout, install with python -m pip install . and run agentforge-sdk --state /tmp/agentforge-demo 7 13 -2. For the repository controller install requirements.txt and the local isolated runner described in the main README.

Create a wave with python -m evaluation.effectiveness_runner BLINDED.json WAVE.json --arm A B C D --ids TASK_ID --tier standard. The preflight reads the blinded manifest, hashes it and writes a resource envelope, with zero provider dispatch.

For a separately authorized wave, use the same arguments with RUN_DIRECTORY in place of WAVE.json and add --execute-authorized --profiles PROFILES.json. Profiles use private operator-local file locations with source, write_roots and optional test_selector, retrievalforge and skills_root. They must contain only public repository tests. A study-owned smoke sentinel checks the independent test transport. Official tests and gold patches stay with the scorer. The run directory pins model identity, public profiles digest, dataset digest and Docker image ID. The model budget reserves before send. Attempts and metadata survive restart, with explicit --retry needed after an interruption. Primary predictions use first attempts.

The evaluation/effectiveness-profiles.example.json template contains placeholder paths and a placeholder snapshot. Resolve the source commit, ensure the public test selection runs in the local image, and publish the matching dependency snapshot before an authorized wave.

Run the existing pinned SWE-bench wrapper in a separate scoring workspace with --dataset_name SWE-bench/SWE-bench_Lite --split test, explicit --instance_ids from the wave, and --predictions_path ARM.predictions.jsonl. Cache each official JSON report under its arm name. Analyze with the same wave arguments, adding --receipts SCORE_DIRECTORY and --runs RUN_DIRECTORY/runs.jsonl. Render with python -m evaluation.effectiveness_dashboard REPORT.json dashboard.html. The denominator includes failed and absent attempts. Unknown cost and token metrics display as unavailable.

The phased design starts with A/B/C/D, then compares Skills, repair and iterative retrieval against D at the same allowance. A separate tight tier repeats only selected pairs under an equal lower allowance. The reranker and mini-SWE-agent are outside this runnable matrix pending a scope-matched adapter. Downstream measured outcomes require an explicitly authorized model run and scorer pass.

## Trace and provider behavior

Set HARNESS_OTLP_TRACES_ENDPOINT to an operator-controlled local OTLP endpoint to trace repository, gateway, tools, Docker, verification and repair decisions. Optional MCP context passes one validated traceparent into the RetrievalForge bridge. Spans include timing and integer token usage and exclude prompts, code and tool arguments. Offline response replay consumes digest-bound responses with no dispatch transport.

The optional ProviderRoutes adapter selects a configured connector before dispatch from its capabilities, per-route rate window and circuit health. After a request starts, ambiguous failure does not send a second request. Streaming cancellation checks the supplied cancellation predicate between chunks and closes the stream. A blocked read is bounded by the transport's configured deadline.
