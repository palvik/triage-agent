# Course material per project step

What to re-read before each step. Paths are relative to
`C:\Users\user\Documents\Naya Colledge\AI Course Docs\Eng`. "Crash course" =
`05 - Agents and LangGraph Workflows/agentic-ai-langgraph-crash-course_junior_ai_engineer.ipynb`.

| Project step | Course material |
|---|---|
| Graph basics: `load_run -> group` (now) | Crash course, part 1 "Core Concepts": The Graph Paradigm; State & State Management + Reducers; Conditional Execution. |
| `classify`: LLM call, `FailureVerdict` | `03 - Prompt Engineering...`, part 4: Structured Output + Pydantic Validation; Exercise 3 "Safe Classification with Retry and Fallback" (= classify -> validate -> retry -> UNKNOWN). Part 3: few-shot prompting. Crash course part 2 (LLM Interaction, Messages) and part 4 (Structured Output). |
| `validate` | `08a - Reliability/reliable_llm_applications.ipynb`, part 3 "Validate at the right layer" (cite only what was returned), part 4 "Choose a recovery policy". |
| Groups in parallel | Crash course, part 4: `Send` (dynamic fan-out, map-reduce) and reducers. |
| `act`: Jira | `08a`, part 6 "Side effects that may have happened" (a retried node must not create a bug twice). `01 - Python/05_http_apis_configuration_logging.ipynb`. |
| Show stopper pause | Crash course: Human approval with `interrupt()`. Module 07: part 8 (thread identity), part 11 (human approval as an API protocol), `demos/demo-7-approval-protocol.ipynb`, exercises `03_hitl_api`, `04_thread_state`. |
| Memory | Module 05: `agents-demo-5-short-term-memory` (checkpointer), `agents-demo-6-long-term-memory-user-preferences` (Store, key-value -> test history), `agents-demo-7-long-term-semantic-memory` (Store with search -> past failures). Embeddings: `04 - RAG/rag-demo-3-embedding.ipynb`. |
| Agent with tools (stage 3) | Crash course part 3 (Tooling, `@tool`), part 4 (Agent Graph with Tools, Tool-Policy Node, Bounding loops: `recursion_limit`). `08a`, part 5 "Bound the request". |
| FastAPI service | Module 07 `from_notebook_to_ai_application.ipynb`: parts 5-7 and 9 (contracts, service before HTTP, FastAPI, predictable errors); `fastapi_primer.ipynb`. |
| Evaluation | `08b - Observability & Evaluation/observability_and_evaluation_for_ai_applications.ipynb`: parts 1-2, 5 (LLM as judge), 6 (Compare versions); `demos/demo-7-judging-the-judge`, `demo-8-comparing-versions`. |
| Presentation: architecture | Module 06 `Designing-Agentic-Workflows_junior_ai_engineer.ipynb`: part 4 (HITL patterns), part 5 (support ticket triage case study - close to ours); exercises `01_where_should_the_human_be`, `02_tool_permission_matrix` (= our action-risk table). Module 05 exercise `00_should_this_be_an_agent` ("why an agent here"). |
| Parsers (already written) | `01 - Python/07_type_hints_generators_dataclasses_and_validation.ipynb` (pydantic), `04_files_csv_json_and_data_payloads.ipynb`. |
