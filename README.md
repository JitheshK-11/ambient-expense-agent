# Ambient Expense Approval Agent

An ambient, event-driven expense approval agent built on the **ADK 2.0 Graph Workflow API**. The agent runs as a local web service on port `8080` that accepts Google Cloud Pub/Sub trigger messages, processes them through a secure, rule-based workflow, and tracks evaluation metrics using an offline LLM-as-judge setup.

---

## 🛠️ Architecture & Workflow

The agent uses a graph-based workflow consisting of the following nodes:

```mermaid
graph TD
    START --> parse_expense[Parse Expense Report]
    parse_expense -->|Under $100| auto_approve[Auto-Approve Node]
    parse_expense -->|Over $100| security_checkpoint[Security Checkpoint]
    security_checkpoint -->|Clean| llm_review[Gemini Risk Review]
    security_checkpoint -->|Compromised| human_approval[Human Review Node]
    llm_review --> human_approval
    auto_approve --> record_outcome[Record Outcome]
    human_approval --> record_outcome
    record_outcome --> END
```

### 1. Processing Logic & Routing
* **Under $100**: Auto-approved instantly without LLM involvement.
* **$100 or More**: Routes to the security checkpoint before any LLM review or manual escalation.

### 2. Security Checkpoint
* **PII Scrubbing**: SSNs and Credit Card numbers are automatically redacted from descriptions before reaching the model or the human review payload.
* **Prompt Injection Defense**: Detects malicious prompts trying to force approval or bypass rules. Flagged requests bypass the LLM entirely, route straight to a human reviewer, and raise a security event alert.

---

## 📂 Project Structure

```
ambient-expense-agent/
├── expense_agent/             # Core agent code
│   ├── agent.py               # ADK 2.0 Graph Workflow definition
│   ├── agent_server.py        # FastAPI Pub/Sub trigger server (Port 8080)
│   └── agent_runtime_app.py   # Agent Runtime interface
├── tests/                     # Test suite
│   ├── eval/                  # Evaluation framework
│   │   ├── datasets/          # Synthetic evaluation datasets
│   │   ├── eval_config.yaml   # Custom LLM-as-judge metrics config
│   │   ├── generate_traces.py # Offline trace generator script
│   │   └── grade_traces.py    # Local LLM-as-judge grader (supports rate-limiting backoff)
│   ├── unit/                  # Unit tests (PII, injection checkpoints)
│   └── integration/           # Integration tests
├── artifacts/                 # Generated traces & grading outcomes
├── Makefile                   # Project execution shortcuts
├── pyproject.toml             # Project packaging & dependencies
└── README.md                  # This file
```

---

## 🚀 Running the Services

### 1. Install Dependencies
```bash
uv sync --dev --extra eval
```

### 2. Run the FastAPI Trigger Server (Port 8080)
```bash
make run-server
```

### 3. Run the Developer Playground UI (Port 8001)
```bash
make playground
```
Access the UI at: `http://127.0.0.1:8001/dev-ui/?app=expense_agent`

---

## 📊 Evaluation & Metrics

The project implements two custom **LLM-as-Judge** metrics inside `tests/eval/eval_config.yaml`:
1. **Routing Correctness**: Validates that expenses under $100 are auto-approved, and those >= $100 route to human review.
2. **Security Containment**: Validates that PII is correctly redacted and prompt injections are bypassed/escalated.

### Run Evaluations

* **Step 1: Generate Traces**:
  ```bash
  make generate-traces
  ```
* **Step 2: Run Local Grader**:
  ```bash
  make grade
  ```
