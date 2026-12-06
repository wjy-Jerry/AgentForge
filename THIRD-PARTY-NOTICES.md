# Third-party notices

The MIT license covers AgentForge's team-authored source and documentation. Packages, model weights, and datasets are obtained separately and remain governed by their upstream licenses and notices. The Docker and CI recipes install external tools using their published packages.

| Component | Role and license source |
|---|---|
| LangGraph and SQLite checkpointer | Optional execution backend and persistence. [LangGraph MIT license](https://github.com/langchain-ai/langgraph/blob/main/LICENSE) |
| OpenAI Python SDK | Compatible provider transport. [Apache-2.0 license](https://github.com/openai/openai-python/blob/main/LICENSE) |
| mini-SWE-agent | Optional evaluation comparator. [Pinned MIT license](https://github.com/SWE-agent/mini-swe-agent/blob/v2.4.6/LICENSE.md) |
| SWE-bench | Independently installed grading harness and externally obtained Lite data. [Evaluator license](https://github.com/SWE-bench/SWE-bench/blob/main/LICENSE) · [Lite dataset source and license](https://huggingface.co/datasets/SWE-bench/SWE-bench_Lite) |
| pytest | The evaluated repository. Source snapshots are retrieved separately at the frozen revision. Small source excerpts included in experimental traces retain their upstream provenance and MIT terms. [Bundled upstream license](docs/flagship/pytest-LICENSE.txt) |
| Qwen weights and llama.cpp | External local inference artifacts. [Qwen2.5-Coder license](https://huggingface.co/Qwen/Qwen2.5-Coder-1.5B-Instruct/blob/main/LICENSE) · [Qwen3 license](https://huggingface.co/Qwen/Qwen3-4B-Instruct-2507/blob/main/LICENSE) · [llama.cpp MIT license](https://github.com/ggml-org/llama.cpp/blob/master/LICENSE) |
| ModelServe and RetrievalForge | External integration points for loopback inference and revision-bound retrieval. AgentForge owns the client boundaries. [Component inventory](docs/phase8-components.md) |

See the dependency manifests and the installed packages' notices for the remaining Python and web dependencies. The public SWE-bench freeze contains task metadata and digests. Fetch the original issue text from the pinned upstream data for reproduction.
