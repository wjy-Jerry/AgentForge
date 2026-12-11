# Real-task pilot

Develop against the frozen SWE-bench Lite development split. Freeze the implementation, model, test runner, and inference limits before opening either holdout. The Verified holdout selects one ordinary maintenance issue each from Django, pytest, SymPy, and Sphinx. It excludes the 24 enrolled Lite instances and uses a fixed dataset revision and selection seed. Keep model-accessible source and issue text separate from scoring files.

## Dataset and scorer

Use Python 3.12 in a Git checkout. Install `swebench==4.1.0` in the scoring environment. Fetch the pinned [Verified Parquet](https://huggingface.co/datasets/SWE-bench/SWE-bench_Verified/resolve/78f471bf655a3137b2e8a75af1501690ec009ec3/data/test-00000-of-00001.parquet) there. The manifest has a code-pinned SHA-256. Export only the necessary task rows and the corresponding shallow Git snapshots to the generation environment.

```sh
python -m evaluation.swe_lite_manifest select-verified \
  --parquet /private/verified.parquet --output /private/verified-manifest.json
python -m evaluation.swe_lite_score \
  --parquet /private/verified.parquet --manifest /private/verified-manifest.json \
  --ids "$INSTANCE_ID" --empty-control --output /private/verified-empty
```

Run the gold and empty controls in fresh directories. Score each arm with `--predictions` and an independent output directory. Keep the full scorer logs in restricted storage. Include every enrolled ID in the denominator and record when a generator emits no patch, when a patch fails to apply, and when the official scorer completes without resolving the task. Put infrastructure failures in a separate column. The [official grader](https://github.com/SWE-bench/SWE-bench/blob/main/docs/guides/evaluation.md) applies the patch in an isolated test environment and evaluates both fail-to-pass and pass-to-pass tests.

AgentForge uses its budgeted wave runner with the Verified manifest and `--split holdout`. Preview the run before supplying a public-only profile and authorizing inference with `--execute-authorized`.

For development, an operator can add `"public_acceptance": {"path": "/public/repro.py", "sha256": "..."}` to a task profile. Use a small pytest test derived from the public issue. The runner requires baseline assertion failure and candidate success in its isolated acceptance step before exporting a patch. Put the same publicly derived check in the external baseline's final validation. Keep the official tests and reference patch in the independent scorer.

```sh
python -m evaluation.effectiveness_runner /public/verified-manifest.json output/verified-plan.json \
  --split holdout --arm B --ids "$INSTANCE_ID"
```

## Comparison protocol

Run one arm at a time behind the same metered relay. Bind the model weight digest, task identity and Git commit, issue text digest, generation image, public selector, patch scope, sampling parameters, total token cap, per-response cap, model call cap, tool cap, and wall-time limit. Preserve provider usage, candidate diffs, official grading receipts, per-tool duration, and each agent's trajectory.

The baseline adapter runs upstream mini-SWE-agent 2.4.6 with its default agent loop and SWE-bench prompt. Install [the baseline dependencies](../requirements-mini-swe.txt) in a separate environment. The common Docker test image must contain Bash, Git, tar, and the task's public test dependencies. The adapter imports the pinned Git tree into a disposable container with no network or host mounts. Use a versioned image ID. Keep the upstream shell actions and AgentForge's typed tools in the comparison record. Their tool counts have different units. Native shell commands can each combine several operations.

```sh
AF_MODEL_RELAY=http://127.0.0.1:18080/v1 python -m evaluation.mini_swe_baseline \
  task.json /public/pinned-source "$IMAGE_ID" output/mini \
  --calls 9 --tools 24 --seconds 180 --selector "$PUBLIC_SELECTOR" --write-root "$SOURCE_ROOT"
```

The relay authenticates to the inference provider and enforces model limits. A local model run has no provider-billed token cost. Report measured input and output tokens and wall time. Report monetary estimates only when the pricing schedule and its version are recorded.

Use identical official acceptance per task. Treat prompt changes, context packing, memory, skills, and retrieval as separate development comparisons. Enable one module at a time on the same selected task IDs and compare both task outcomes and where failures occurred. Record which experiment led to the frozen holdout configuration.
