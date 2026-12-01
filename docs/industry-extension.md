# AgentForge industry extension

Install the development package with python -m pip install . and run agentforge-sdk --state LOCAL_STATE 7 13 -2. The arithmetic CLI uses only the standard library. Install the separate repository requirements before using the repository controller or LangGraph backend.

FunctionModel converts SDK messages into Chat Completions requests. Provide a transport with the operator's endpoint and retry policy. The adapter preserves call IDs through streaming, validates the entire tool turn before execution and requires a separate approval before each write. Capability-based model selection runs before a send.

repository_agent uses the existing pinned Git importer, exact edit contract and acceptance interface. It runs public and private checks separately, then stages the patch by digest without applying it to the source checkout. Its tool budget counts SDK actions. One patch verification action performs four runner calls under one deadline.

Install requirements-mcp.txt for MCPRegistry. Each operator configuration names a local executable, a namespace, a timeout and closed JSON schemas for the allowed tool names. An executable inherits the MCP process owner's privileges. Treat it as trusted code. MCP annotations do not authorize tools.

An operator profile can set skills_root to a distinct directory and skills_mode to selected or all. Reference files below references are read only on demand. The bundled Skills are advisory and contain no scripts. The selected mode uses lexical metadata routing.

Install requirements-telemetry.txt and pass Trace.otlp an explicit exporter endpoint. Supply the tracer to NativeRuntime. Spans carry hashed run identity and measurements rather than prompts or tool payloads. RecordedTransport reuses scrubbed responses by request digest and has no network connector.

Run python -m evaluation.industry_microbench runtime-raw.json for context, scheduling and SQLite timings. Run python -S -m evaluation.industry_study blinded.json study-envelope.json for the frozen SWE-bench matrix. The existing evaluation.swe_lite_manifest exporter and v11_swebench_grade wrapper accept independently produced predictions. Keep the scoring inputs out of the prediction workspace and freeze model identity and budgets before evaluating the holdout.
