# Ambient Expense-Approval Agent (ADK 2.0)

> **Fully vibe coded** during the [5-Day AI Agents: Intensive Vibe Coding Course With Google](https://rsvp.withgoogle.com/events/google-x-kaggle-5-day-genai).
> No hand-written logic was harmed in the making of this project.

An event-driven, ambient expense-approval agent built using the **Google Agent Development Kit (ADK) 2.0 Graph Workflow API**. It processes Pub/Sub JSON events representing expense reports, scrubs PII, defends against prompt injections, evaluates risk using LLMs, and handles Human-in-the-Loop (HITL) approval when necessary.

---

## Architecture & Workflow

The agent uses a directed graph workflow (`Workflow` API) to route expenses:

```mermaid
graph TD
    Start[Event Received] --> Parser[Parse Pub/Sub Payload]
    Parser --> Threshold{Amount < $100?}
    Threshold -- Yes --> AutoApprove[Auto-Approve node]
    Threshold -- No --> Security[Security Checkpoint]
    
    Security --> ScrubPII[Scrub SSN & Credit Card numbers]
    Security --> InjectionCheck{Prompt Injection?}
    
    InjectionCheck -- Yes --> HumanGateDirect[Human Approval Gate - Bypasses LLM reviewer]
    InjectionCheck -- No --> RiskReview[LLM Risk Reviewer - Gemini Model]
    
    RiskReview --> HumanGate[Human Approval Gate]
    HumanGateDirect --> RecordOutcome[Record Outcome node]
    HumanGate --> RecordOutcome
    
    AutoApprove --> End[Output Result]
    RecordOutcome --> End
```

### Business & Security Rules

1. **Auto-Approval** — Expenses under $100 are immediately auto-approved with no LLM evaluation or human interaction.
2. **Security Checkpoint** — Expenses $100 or more go through a security checkpoint before any LLM review:
   - **PII Scrubbing**: SSNs and credit card numbers are redacted from description/payloads to ensure they never leak to logs, models, or human prompts.
   - **Prompt Injection Defense**: If malicious instructions are detected in the description, the workflow bypasses the LLM reviewer entirely and routes directly to the human reviewer as a security flag.
3. **Risk Review** — Safe high-value expenses are assessed for risk by `gemini-2.5-flash`.
4. **Human Gate** — Pauses workflow execution using `adk_request_input` to await manual approval (yes/no) from a human.
5. **Outcome Recording** — Once approved or rejected, the final decision is saved and returned.

---

## Project Structure

```
ambient-expense-agent/
├── expense_agent/
│   ├── agent.py            # Graph workflow definition (nodes, edges, human gate)
│   ├── config.py           # Threshold ($100) and model config settings
│   ├── fast_api_app.py     # Ambient local FastAPI server (port 8080) for Pub/Sub push
│   └── app_utils/          # Utility functions for PII scrub and injection detection
├── tests/
│   ├── unit/               # Local unit tests
│   ├── integration/        # Local integration tests (API & agent loops)
│   └── eval/               # Evaluation framework
│       ├── datasets/       # Synthetic eval dataset (5 diverse cases)
│       ├── generate_traces.py  # Local workflow run/HITL simulator trace generator
│       ├── grade_traces.py     # Deterministic grading script (routing & security metrics)
│       └── eval_config.yaml    # Metric declarations
├── Makefile                # Automation targets (install, playground, generate-traces, grade)
├── GEMINI.md               # AI development rules and guidelines
└── pyproject.toml          # Project dependencies (FastAPI, ADK, etc.)
```

---

## Getting Started

### Requirements

- **Python** — Managed via `uv`
- **Gemini API Key** — Set in a `.env` file at the root:
  ```env
  GEMINI_API_KEY="your-api-key-here"
  ```

### Installation

```bash
make install
```

### Run the Ambient Local Service

Launch the FastAPI server on port 8080:

```bash
make playground
```

This starts the ambient event handler. It accepts both raw JSON payloads and base64-encoded Pub/Sub push messages, and automatically normalizes subscription paths to clean session records.

**Example Push Event:**

```bash
curl -X POST http://127.0.0.1:8080/ \
  -H "Content-Type: application/json" \
  -d '{"message": {"data": "eyJhbW91bnQiOiAxNTAuMCwgInN1Ym1pdHRlciI6ICJhbGljZUBjb21wYW55LmNvbSIsICJjYXRlZ29yeSI6ICJzb2Z0d2FyZSIsICJkZXNjcmlwdGlvbiI6ICJJREUgTGljZW5zZSIsICJkYXRlIjogIjIwMjYtMDYtMDYifQ=="}, "subscription": "projects/my-project/subscriptions/software-expenses"}'
```

---

## Commands

| Command | Description |
|---|---|
| `make install` | Install dependencies via uv |
| `make playground` | Launch local FastAPI server on port 8080 |
| `make generate-traces` | Run 5 synthetic eval scenarios and simulate HITL decisions |
| `make grade` | Grade traces against routing and security metrics |
| `uv run pytest tests/unit tests/integration` | Run unit and integration tests |

---

## Evaluation & Quality Testing

The project uses local evaluation metrics to maintain quality without relying on cloud credentials or hitting rate limits.

### Run Tests

```bash
uv run pytest tests/unit tests/integration
```

### Generate Evaluation Traces

Executes 5 synthetic scenarios and simulates human approval decisions to produce trace records:

```bash
make generate-traces
```

### Grade Traces

Evaluates generated traces against `routing_correctness` and `security_containment` metrics:

```bash
make grade
```

Outputs a score table (1.0 to 5.0) and stores results in `artifacts/grade_results/results_latest.json`.

---

## Vibe Coded With

This project was built entirely through AI-assisted vibe coding as part of Google's 5-Day AI Agents Intensive. The graph workflow design, security rules, PII scrubbing logic, HITL integration, and evaluation framework were all generated and iterated through natural language prompts — zero boilerplate written by hand.

---

## License

MIT — do whatever you want with it.
