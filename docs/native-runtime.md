# Native runtime and SDK

The advanced repository workflow keeps its Git importer, tool gate, scoped patch contract, independent tests, model ledger and approval checkpoints. Its profile can select `workflow_backend: native`. The default remains LangGraph. The setting is independent of the repair strategy. Both schedulers invoke the same handlers and route using the same returned phase. Existing default profile hashes are preserved.

`harness.sdk.NativeRuntime` is a separate standard-library Python API for new tool-calling tasks. `ModelProvider` supplies typed `ModelReply` values, a registry supplies validated handler functions and schemas, and `CheckpointStore` supplies exclusive ownership and transactional journal updates. The documented provider/controller bounds are explicit. The runtime passes a cooperative request timeout, accounts for each started decision or tool call and never spends more reservations after the run deadline. A misbehaving integration cannot be forcibly interrupted inside the process. Register tools with appropriate resource isolation. The runtime tests use deterministic model decisions, not a commercial API.

```sh
python -S -m unittest discover -s tests -p test_native_sdk.py -v
python -S -m unittest discover -s tests -p test_native_dag.py -v
python -S -m harness.sdk_cli --state /tmp/agentforge-sdk-demo 7 13 -2
```

Registration carries access by construction. Write handlers require approval bound to the stored action ID. The SQLite lock excludes a second worker while a handler runs. Each reservation is committed before execution. An interrupted model attempt keeps its reservation charged. Known transient reads can be retried within limits. An invoked write with no durable outcome stops as `write_outcome_unknown` for operator reconciliation. It is never automatically replayed. Local checkpoint data can hold user prompts and tool results. The event journal records metadata and exception classes only. Use an appropriate local state directory and retention policy.

The non-repository CLI is intentionally small. It sums bounded integers using a deterministic controller and a typed read-only tool. The repository workflow's controlled fixture verifies multi-file repair, isolated acceptance, and approval using each scheduler. The SDK provider protocol and the existing repository provider ledger serve different adapters at this point.

`ContextProvider` can attach read-only evidence before the first decision. Its data is bounded and persisted once with an untrusted role that each model adapter must respect. `Verifier` accepts the final outcome. When configured, `FileArtifacts` stores the accepted JSON by SHA-256 and verifies the bytes on read. A restart reuses existing context and an already completed result. Increment the runtime version if the provider, verifier, or registered tool behavior changes.

`harness.dag.run_dag` validates dependencies and overlapping unordered writes before scheduling. It runs independent read tasks through a bounded executor and serializes writes. A replan can supply previous results. A change in a task revision or any dependency revision changes its lineage, so affected results are recalculated. Registered functions must accurately declare their effects and check cancellation cooperatively. `on_result` lets an application persist ordered results. An external write that reports failure needs reconciliation before replay. For uncertain writes caused by process death, use the SDK write journal or an equivalent application journal with intent records.
