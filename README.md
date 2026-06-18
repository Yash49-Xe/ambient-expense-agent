# Ambient Expense-Approval Agent (ADK 2.0)

This repository contains an event-driven, ambient expense-approval agent built using the **Google Agent Development Kit (ADK) 2.0 Graph Workflow API**. It processes Pub/Sub JSON events representing expense reports, scrubs PII/defends against prompt injections, evaluates risk using LLMs, and handles Human-in-the-Loop (HITL) approval when necessary.

---

## 🚀 Architecture & Workflow

The agent uses a directed graph workflow (`Workflow` API) to route expenses:

```mermaid
graph TD
    Start[Event Received] --> Parser[Parse Pub/Sub Payload]
    Parser --> Threshold{Amount < $100?}
    Threshold -- Yes --> AutoApprove[Auto-Approve node]
    Threshold -- No --> Security[Security Checkpoint]
    
    Security --> ScrubPII[Scrub SSN & Credit Card numbers]
    Security --> InjectionCheck{Prompt Injection?}
    
    InjectionCheck -- Yes --> HumanGateDirect[Human Approval Gate <br> Bypasses LLM reviewer]
    InjectionCheck -- No --> RiskReview[LLM Risk Reviewer <br> Gemini Model]
    
    RiskReview --> HumanGate[Human Approval Gate]
    HumanGateDirect --> RecordOutcome[Record Outcome node]
    HumanGate --> RecordOutcome
    
    AutoApprove --> End[Output Result]
    RecordOutcome --> End
```

### Business & Security Rules:
1. **Auto-Approval**: Expenses under **$100** are immediately auto-approved with no LLM evaluation or human interaction.
2. **Security Checkpoint**: Expenses **$100 or more** go through a security checkpoint before any LLM review:
   - **PII Scrubbing**: SSNs and credit card numbers are redacted from description/payloads to ensure they never leak to logs, models, or human prompts.
   - **Prompt Injection Defense**: If malicious instructions (e.g., trying to bypass rules or force auto-approval) are detected in the description, the workflow bypasses the LLM reviewer entirely and routes directly to the human reviewer as a security flag.
3. **Risk Review**: Safe high-value expenses are assessed for risk by an LLM (`gemini-2.5-flash`).
4. **Human Gate**: Pauses workflow execution using `adk_request_input` to await manual approval (yes/no) from a human.
5. **Outcome Recording**: Once approved/rejected, the final decision is saved and returned.

---

## 📂 Project Structure

```
ambient-expense-agent/
├── expense_agent/
│   ├── agent.py            # Graph workflow definition (nodes, edges, human gate)
│   ├── config.py           # Threshold ($100) and model config settings
│   ├── fast_api_app.py     # Ambient local FastAPI server (port 8080) for Pub/Sub push
│   └── app_utils/          # Utility functions for PII scrub and injections
├── tests/
│   ├── unit/               # Local unit tests
│   ├── integration/        # Local integration tests (API & agent loops)
│   └── eval/               # Evaluation framework
│       ├── datasets/       # Synthetic eval dataset (5 diverse cases)
│       ├── generate_traces.py # Local workflow run/HITL simulator trace generator
│       ├── grade_traces.py # Deterministic python grading script (routing & security metrics)
│       └── eval_config.yaml# Metric declarations
├── Makefile                # Automation targets (install, playground, generate-traces, grade)
├── GEMINI.md               # AI development rules and guidelines
└── pyproject.toml          # Project dependencies (FastAPI, ADK, etc.)
```

---

## 🛠️ Commands & Getting Started

### 1. Requirements & Authentication
- **Python**: Installed and managed via `uv`.
- **API Key**: Set your Gemini API key in a `.env` file at the root:
  ```env
  GEMINI_API_KEY="your-api-key-here"
  ```

### 2. Dependency Setup
Install project dependencies with `agents-cli`:
```bash
make install
```

### 3. Run the Ambient Local Service
Launch the FastAPI server on port **8080**:
```bash
make playground
```

This starts the ambient event handler. It accepts both raw JSON payloads and base64-encoded Pub/Sub push messages (automatically normalizes subscription paths to clean session records).

**Example Push Event (`curl` command):**
```bash
curl -X POST http://127.0.0.1:8080/ \
  -H "Content-Type: application/json" \
  -d '{"message": {"data": "eyJhbW91bnQiOiAxNTAuMCwgInN1Ym1pdHRlciI6ICJhbGljZUBjb21wYW55LmNvbSIsICJjYXRlZ29yeSI6ICJzb2Z0d2FyZSIsICJkZXNjcmlwdGlvbiI6ICJJREUgTGljZW5zZSIsICJkYXRlIjogIjIwMjYtMDYtMDYifQ=="}, "subscription": "projects/my-project/subscriptions/software-expenses"}'
```

---

## 📊 Evaluation & Quality Testing

To maintain high quality without relying on cloud credentials or exceeding rate limits, the project uses local evaluation metrics:

### 1. Run Automated Unit/Integration Tests
Execute tests to verify graph structure, server endpoints, and agent behavior:
```bash
uv run pytest tests/unit tests/integration
```

### 2. Generate Evaluation Traces
Execute the 5 synthetic evaluation scenarios and simulate human approval decisions to produce trace records:
```bash
make generate-traces
```

### 3. Grade Traces
Evaluate the generated traces against custom quality metrics (`routing_correctness` and `security_containment`):
```bash
make grade
```

This runs a local deterministic grader to generate a score table (from 1.0 to 5.0) and stores the outputs in `artifacts/grade_results/results_latest.json`.
