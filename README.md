# 🎭 Sutradhar (सूत्रधार)
> **Autonomous, Cross-Domain Multi-Agent Orchestration Framework with Policy Compliance & Closed-Loop Procedural Memory**

---

## 📌 Table of Contents
1. [Overview](#-overview)
2. [Key Features](#-key-features)
3. [System Architecture](#-system-architecture)
4. [Installation & Requirements](#-installation--requirements)
5. [How to Run](#-how-to-run)
6. [Interactive Walkthrough & The Learning Trajectory](#-interactive-walkthrough--the-learning-trajectory)
7. [How It Works (Under the Hood)](#-how-it-works-under-the-hood)
8. [Database Schema (SQLite WAL)](#-database-schema-sqlite-wal)
9. [Explainer Slide Deck](#-explainer-slide-deck)

---

## 🌟 Overview

**Sutradhar (सूत्रधार)** — named after the traditional Indian theatrical narrator/stage director who coordinates every performer — is a standalone, lightweight multi-agent orchestration framework written purely in Python with **zero external LLM API dependencies**.

It addresses the fundamental challenges of deploying autonomous AI agents in high-stakes environments:
- **Dependency Planning:** Decomposing goals into Directed Acyclic Graphs (DAGs).
- **Safety & Sandboxing:** Validating and isolating code execution via restricted subprocesses.
- **Regulatory Governance:** Auditing generated artifacts against formal municipal and safety policies via vector similarity (TF-IDF).
- **Human-in-the-Loop (HITL):** Enforcing explicit human sign-offs before critical actions execute.
- **Closed-Loop Procedural Learning:** Translating human rejection feedback into persistent strategy tips that prevent repeated mistakes in future executions.

---

## 🚀 Key Features

* **Terminal-Native UI:** Rich dashboard with dynamic DAG visualizer, status indicators, and formatted code review screens.
* **Specialist Agent Pool (ReAct):**
  * 🗺️ **Global Planner:** Decomposes objectives into dependent subtasks (`plan` ➔ `code` ➔ `govern`).
  * 💻 **Software Specialist:** Generates Python modules and validates them iteratively in an isolated sandbox.
  * ⚖️ **Governance Specialist:** Verifies code compliance against strict data retention and auditing policies.
* **MCP-Style Standardized Tools:**
  * 🧪 `CodeSandboxTool`: Validates against 13 blocked unsafe patterns (`os.system`, `shutil.rmtree`, `eval`, socket calls) before executing.
  * 📚 `KnowledgeQueryTool`: Pure standard library TF-IDF vector retrieval engine for policy documents.
* **Closed-Loop Learning:** Human rejection feedback triggers immediate strategy tip synthesis and commits it to SQLite procedural memory, automatically conditioning subsequent runs.

---

## 🏗️ System Architecture

![Sutradhar Multi-Agent Architecture](./assets/architecture.jpg)

```
                               ┌─────────────────┐
                               │   User / Human  │
                               └────────┬────────┘
                                        │
                                        ▼
                              ┌───────────────────┐
                              │  HITL Review Gate │◄────────┐
                              └────────▲──────────┘         │
                                       │                    │ Rejection Feedback
                                ┌──────┴──────┐             │
                        ┌───────┤  Conductor  ├─────────────┤
                        │       └──────┬──────┘             │
                        │              │                    ▼
                        ▼              ▼           ┌─────────────────┐
                 ┌─────────────┐┌─────────────┐    │   Procedural    │
                 │ Task DAG    ││  Software   │    │     Memory      │
                 │ (plan, code,││  Specialist │    │ (Strategy Tips) │
                 │  govern)    ││   (ReAct)   │    └────────┬────────┘
                 └──────┬──────┘└──────┬──────┘             │
                        │              │                    │ Injected Constraints
                        ▼              ▼                    ▼
                 ┌─────────────┐┌─────────────┐    ┌─────────────────┐
                 │ Governance  ││ CodeSandbox │    │  Next Iteration │
                 │ Specialist  ││    Tool     │    │  (Compliant)    │
                 └─────────────┘└─────────────┘    └─────────────────┘
```

---

## 📦 Installation & Requirements

### 1. Prerequisites
- **Python 3.10+** (Tested on Python 3.10, 3.11, 3.12, 3.14)
- **Windows / Linux / macOS**

### 2. Dependencies
Sutradhar runs out of the box with standard Python libraries. `rich` is used for terminal UI styling.

```bash
pip install rich
```

*(Optional: If you want to view the legacy web dashboard, `pip install streamlit>=1.28.0`)*

---

## ⚡ How to Run

### Step 1: Open your Terminal / Command Prompt

On **Windows CMD**:
```cmd
d:
cd "123 BUILD WITH BHRAT\sutradhar"
```

On **PowerShell**:
```powershell
Set-Location "d:\123 BUILD WITH BHRAT\sutradhar"
```

On **Linux / macOS**:
```bash
cd "/path/to/sutradhar"
```

### Step 2: Launch the Conductor

```bash
python sutradhar_core.py
```

### Step 3: Interactive Prompts
1. **Objective:** Press `Enter` to use the pre-configured citizen grievance validation objective, or type your own custom goal.
2. **Reset Database:** Type `Y` (recommended for testing the full learning cycle) and press `Enter`.

---

## 🔄 Interactive Walkthrough & The Learning Trajectory

To demonstrate how the system learns from human intervention, follow this 2-minute walkthrough:

```
[Attempt 1: Unconditioned Generation]
   ├── Global Planner constructs the DAG.
   ├── Software Agent drafts validation logic (without memory constraints).
   ├── Code executes in sandbox successfully.
   └── 🔐 HITL Gate pauses execution and requests human review in the terminal.
```

### 1. Rejecting Non-Compliant Drafts (Teaching the System)
When the interactive review prompt appears:
1. Press **`R`** (Reject).
2. Enter the feedback:
   ```text
   Missing timestamp validation
   ```
3. **What happens:**
   * Sutradhar catches the rejection.
   * `synthesize_strategy_tip()` extracts the constraint and commits **Tip #1** to `procedural_memory`.
   * The task is re-queued for **Attempt 2**.

### 2. Conditioned Re-execution (Verified Compliance)
```
[Attempt 2: Injected Procedural Memory]
   ├── Conductor pulls relevant tips from procedural_memory.
   ├── Software Agent injects constraints into prompt context.
   ├── Generated code now includes mandatory ISO-8601 'timestamp' checks & AUDIT logging.
   ├── Governance Agent verifies compliance against policy POL-001 & POL-006.
   └── 🔐 HITL Gate displays the compliant code + audit report.
```
3. Press **`A`** (Approve).
4. All DAG tasks complete with `APPROVED` status!

---

## ⚙️ How It Works (Under the Hood)

### 1. ReAct Specialist Loop
Both the `SoftwareAgent` and `GovernanceAgent` follow the canonical **Reasoning + Acting (ReAct)** pattern:
* **THINK:** Analyzes requirements, reviews error traces or policy catalogs.
* **ACT:** Executes tools (`CodeSandboxTool` or `KnowledgeQueryTool`).
* **OBSERVE:** Reads stdout, stderr, or similarity matches, deciding whether to retry or emit provisional output.

### 2. Subprocess Safety Barrier
`CodeSandboxTool` acts as an MCP-compliant sandbox. Before running any script in a temporary file, it validates the code with AST/Regex safety filters:
```python
BLOCKED_PATTERNS = [
    r"\bos\.system\b", r"\bos\.popen\b", r"\bshutil\.rmtree\b",
    r"\bsubprocess\.", r"\beval\s*\(", r"\bexec\s*\(",
    r"\bsocket\.", r"\brequests\.", r"\bhttpx\."
]
```

### 3. Policy Retrieval (Pure Python TF-IDF)
`KnowledgeQueryTool` implements term-frequency inverse-document-frequency with cosine similarity in pure Python standard library:
$$\text{TF}(t, d) = \frac{f_{t,d}}{|d|}, \quad \text{IDF}(t) = \ln\left(\frac{1 + N}{1 + \text{DF}(t)}\right) + 1$$
This avoids heavyweight dependencies like `scikit-learn` or external vector databases while delivering sub-millisecond document ranking.

---

## 🗄️ Database Schema (SQLite WAL)

Sutradhar stores all operational telemetry and learning states in `sutradhar.db` configured with `PRAGMA journal_mode=WAL` for concurrent non-blocking reads and writes:

| Table | Purpose | Key Attributes |
|---|---|---|
| `task_dag` | Tracks task execution lifecycle | `task_id`, `agent_type`, `dependencies`, `status`, `payload`, `output` |
| `procedural_memory` | Long-term strategy tips synthesized from rejections | `tip_id`, `trigger_context`, `strategy_instruction`, `provenance_session` |
| `municipal_policies` | Pre-seeded governance rules | `policy_id`, `section`, `title`, `content`, `risk_level` |
| `execution_log` | High-resolution trace log for auditing | `log_id`, `task_id`, `event_type`, `message`, `timestamp` |

---

## 📊 Explainer Slide Deck

An interactive, presentation-ready HTML slide deck is included with the project:

- **File:** `sutradhar_explainer.html`
- **How to view:** Simply double-click `sutradhar_explainer.html` to open it in any web browser (Chrome, Edge, Safari, Firefox). Use the arrow keys (`←` / `→`) or on-screen buttons to navigate through the 11 animated slides.

---

## 📄 License & Attribution
Crafted as a production-grade multi-agent architecture for autonomous policy governance and procedural learning. Free to modify and adapt.
