"""
Sutradhar (sutradhar) -- Cross-domain Multi-Agent Orchestration Framework
================================================================================
TERMINAL-ONLY VERSION — No browser, no Streamlit.
Run:  python sutradhar_core.py

Everything runs in this one terminal window:
  * Rich live dashboard (DAG status, execution log, procedural memory)
  * Interactive HITL review queue (approve / reject with feedback)
  * Closed-loop procedural memory learning
  * ReAct specialist agents (Software + Governance)
  * MCP-style Code Sandbox + Knowledge Query tools
  * SQLite state persistence (sutradhar.db)
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import uuid
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

# ---------------------------------------------------------------------------
# Rich — beautiful terminal output
# ---------------------------------------------------------------------------
try:
    from rich.console import Console
    from rich.table import Table
    from rich.panel import Panel
    from rich.syntax import Syntax
    from rich.text import Text
    from rich.columns import Columns
    from rich.rule import Rule
    from rich.prompt import Prompt, Confirm
    from rich.progress import SpinnerColumn, TextColumn, Progress
    from rich import box as rich_box
    HAS_RICH = True
except ImportError:
    HAS_RICH = False

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

DB_PATH: Path = Path(__file__).resolve().parent / "sutradhar.db"
SESSION_ID: str = datetime.now(timezone.utc).strftime("session-%Y%m%d-%H%M%S")
HITL_POLL_INTERVAL: float = 0.5
MAX_SOFTWARE_ATTEMPTS: int = 4

# Suppress logger spam in terminal mode — we have our own output
logging.basicConfig(level=logging.WARNING,
                    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger("sutradhar")

# ---------------------------------------------------------------------------
# Policy knowledge base
# ---------------------------------------------------------------------------

POLICY_DOCUMENTS: List[Dict[str, str]] = [
    {
        "id": "data-retention-001",
        "title": "Data Retention & Timestamp Integrity",
        "text": (
            "All database validation scripts must verify that input records contain "
            "a valid ISO-8601 timestamp field named 'timestamp' before performing "
            "calculations or aggregations. Records missing timestamps must be rejected "
            "with an explicit error message. Never silently drop records."
        ),
    },
    {
        "id": "sandbox-safety-002",
        "title": "Sandbox Execution Safety",
        "text": (
            "Generated code must not invoke os.system, shutil.rmtree, subprocess.call "
            "with shell=True, or perform network I/O. All file operations must be "
            "confined to temporary directories created at runtime."
        ),
    },
    {
        "id": "audit-logging-003",
        "title": "Audit Logging Requirements",
        "text": (
            "Validation scripts must emit structured audit logs including record count, "
            "timestamp range, and pass/fail status. Logs must be written to stdout."
        ),
    },
    {
        "id": "sla-compliance-004",
        "title": "SLA Draft Compliance",
        "text": (
            "Service Level Agreement drafts must include explicit uptime percentage, "
            "response-time targets, and a verification timestamp clause."
        ),
    },
    {
        "id": "pii-scrubbing-005",
        "title": "PII Scrubbing and Redaction Rules",
        "text": (
            "Personally Identifiable Information (PII) including citizen IDs, "
            "names, and contact details must be hashed before sending to external APIs "
            "or subprocess tools."
        ),
    },
    {
        "id": "eu-ai-act-006",
        "title": "EU AI Act High-Risk Model Auditing",
        "text": (
            "For high-risk workflows, the system must produce an append-only "
            "cryptographic transaction log of model inputs, generated code, "
            "and human sign-off actions."
        ),
    },
]

# ---------------------------------------------------------------------------
# SQLite persistence layer
# ---------------------------------------------------------------------------


class DatabaseManager:
    """Thread-safe SQLite with WAL mode."""

    def __init__(self, db_path: Path = DB_PATH) -> None:
        self.db_path = db_path
        self._init_schema()
        self._seed_policies()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=30, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA synchronous=NORMAL")
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS task_dag (
                    task_id       TEXT PRIMARY KEY,
                    description   TEXT NOT NULL,
                    agent_type    TEXT NOT NULL,
                    dependencies  TEXT NOT NULL DEFAULT '[]',
                    status        TEXT NOT NULL DEFAULT 'pending',
                    payload       TEXT NOT NULL DEFAULT '{}',
                    output        TEXT NOT NULL DEFAULT '',
                    created_at    TEXT NOT NULL DEFAULT (datetime('now')),
                    updated_at    TEXT NOT NULL DEFAULT (datetime('now'))
                );
                CREATE TABLE IF NOT EXISTS procedural_memory (
                    tip_id               INTEGER PRIMARY KEY AUTOINCREMENT,
                    trigger_context      TEXT NOT NULL,
                    strategy_instruction TEXT NOT NULL,
                    provenance_session   TEXT NOT NULL,
                    created_at           TEXT NOT NULL DEFAULT (datetime('now'))
                );
                CREATE TABLE IF NOT EXISTS municipal_policies (
                    policy_id    TEXT PRIMARY KEY,
                    section      TEXT NOT NULL,
                    title        TEXT NOT NULL,
                    content      TEXT NOT NULL,
                    risk_level   TEXT NOT NULL,
                    last_updated TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS execution_log (
                    log_id     INTEGER PRIMARY KEY AUTOINCREMENT,
                    task_id    TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    message    TEXT NOT NULL,
                    timestamp  TEXT NOT NULL DEFAULT (datetime('now'))
                );
                CREATE INDEX IF NOT EXISTS idx_task_status ON task_dag(status);
                CREATE INDEX IF NOT EXISTS idx_log_task    ON execution_log(task_id);
            """)
            # Schema migration for existing databases
            existing = {r[1] for r in conn.execute("PRAGMA table_info(task_dag)").fetchall()}
            for col in ("created_at", "updated_at"):
                if col not in existing:
                    conn.execute(
                        f"ALTER TABLE task_dag ADD COLUMN {col} TEXT "
                        "NOT NULL DEFAULT (datetime('now'))"
                    )
            pm_cols = {r[1] for r in conn.execute("PRAGMA table_info(procedural_memory)").fetchall()}
            if "created_at" not in pm_cols:
                conn.execute(
                    "ALTER TABLE procedural_memory ADD COLUMN created_at TEXT "
                    "NOT NULL DEFAULT (datetime('now'))"
                )

    def _seed_policies(self) -> None:
        with self._connect() as conn:
            if conn.execute("SELECT COUNT(*) FROM municipal_policies").fetchone()[0] > 0:
                return
            rows = [
                ("POL-001", "Section 4.1",  "Grievance Record Fields Verification",
                 POLICY_DOCUMENTS[0]["text"], "HIGH",     "2026-08-15"),
                ("POL-002", "Section 9.3",  "PII Scrubbing and Redaction Rules",
                 POLICY_DOCUMENTS[4]["text"], "CRITICAL", "2026-06-20"),
                ("POL-003", "Section 12.5", "High-Stakes Decision Isolation",
                 POLICY_DOCUMENTS[1]["text"], "CRITICAL", "2026-08-01"),
                ("POL-004", "Section 18.2", "Code Sandbox Subprocess Restrictions",
                 POLICY_DOCUMENTS[1]["text"], "HIGH",     "2026-07-10"),
                ("POL-005", "Section 22.4", "EU AI Act High-Risk Model Auditing",
                 POLICY_DOCUMENTS[5]["text"], "HIGH",     "2026-08-20"),
                ("POL-006", "Section 3.5",  "Audit Logging Requirements",
                 POLICY_DOCUMENTS[2]["text"], "MEDIUM",   "2026-08-01"),
            ]
            conn.executemany("INSERT OR IGNORE INTO municipal_policies VALUES (?,?,?,?,?,?)", rows)

    # -- Logging ----------------------------------------------------------------

    def log_event(self, task_id: str, event_type: str, message: str) -> None:
        try:
            with self._connect() as conn:
                conn.execute(
                    "INSERT INTO execution_log (task_id, event_type, message) VALUES (?,?,?)",
                    (task_id, event_type, message[:2000]),
                )
        except Exception:
            pass

    def get_recent_logs(self, limit: int = 15) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM execution_log ORDER BY log_id DESC LIMIT ?", (limit,)
            ).fetchall()
        return [dict(r) for r in rows]

    def get_task_logs(self, task_id: str) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM execution_log WHERE task_id=? ORDER BY log_id",
                (task_id,),
            ).fetchall()
        return [dict(r) for r in rows]

    # -- Task DAG ---------------------------------------------------------------

    def upsert_task(self, task_id: str, description: str, agent_type: str,
                    dependencies: List[str], status: str = "pending",
                    payload: Optional[Dict[str, Any]] = None, output: str = "") -> None:
        with self._connect() as conn:
            conn.execute("""
                INSERT INTO task_dag
                    (task_id, description, agent_type, dependencies,
                     status, payload, output, created_at, updated_at)
                VALUES (?,?,?,?,?,?,?, datetime('now'), datetime('now'))
                ON CONFLICT(task_id) DO UPDATE SET
                    description=excluded.description,
                    agent_type=excluded.agent_type,
                    dependencies=excluded.dependencies,
                    status=excluded.status,
                    payload=excluded.payload,
                    output=excluded.output,
                    updated_at=datetime('now')
            """, (task_id, description, agent_type, json.dumps(dependencies),
                  status, json.dumps(payload or {}), output))

    def update_task_status(self, task_id: str, status: str) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE task_dag SET status=?, updated_at=datetime('now') WHERE task_id=?",
                (status, task_id))

    def update_task_output(self, task_id: str, output: str) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE task_dag SET output=?, updated_at=datetime('now') WHERE task_id=?",
                (output, task_id))

    def update_task_payload(self, task_id: str, payload: Dict[str, Any]) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE task_dag SET payload=?, updated_at=datetime('now') WHERE task_id=?",
                (json.dumps(payload), task_id))

    def get_task(self, task_id: str) -> Optional[Dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM task_dag WHERE task_id=?", (task_id,)).fetchone()
        return self._row(row) if row else None

    def get_all_tasks(self) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM task_dag ORDER BY created_at, task_id").fetchall()
        return [self._row(r) for r in rows]

    def get_tasks_by_status(self, status: str) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM task_dag WHERE status=? ORDER BY task_id", (status,)).fetchall()
        return [self._row(r) for r in rows]

    def get_municipal_policies(self) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM municipal_policies ORDER BY policy_id").fetchall()
        return [dict(r) for r in rows]

    @staticmethod
    def _row(row: sqlite3.Row) -> Dict[str, Any]:
        return {
            "task_id":      row["task_id"],
            "description":  row["description"],
            "agent_type":   row["agent_type"],
            "dependencies": json.loads(row["dependencies"]),
            "status":       row["status"],
            "payload":      json.loads(row["payload"]),
            "output":       row["output"],
            "created_at":   row["created_at"],
            "updated_at":   row["updated_at"],
        }

    # -- Procedural memory -------------------------------------------------------

    def add_strategy_tip(self, trigger_context: str, strategy_instruction: str,
                         provenance_session: str = SESSION_ID) -> int:
        with self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO procedural_memory (trigger_context, strategy_instruction, "
                "provenance_session) VALUES (?,?,?)",
                (trigger_context, strategy_instruction, provenance_session))
            return int(cur.lastrowid)

    def get_all_tips(self) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM procedural_memory ORDER BY tip_id DESC").fetchall()
        return [dict(r) for r in rows]

    def get_relevant_tips(self, keywords: List[str]) -> List[str]:
        tips = self.get_all_tips()
        kws = {k.lower() for k in keywords}
        seen: set = set()
        result: List[str] = []
        for tip in tips:
            ctx   = tip["trigger_context"].lower()
            instr = tip["strategy_instruction"].lower()
            if any(kw in ctx or kw in instr for kw in kws):
                if tip["strategy_instruction"] not in seen:
                    result.append(tip["strategy_instruction"])
                    seen.add(tip["strategy_instruction"])
        return result

    def reset_all(self) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM task_dag")
            conn.execute("DELETE FROM procedural_memory")
            conn.execute("DELETE FROM execution_log")


# ---------------------------------------------------------------------------
# MCP-style tool layer
# ---------------------------------------------------------------------------


@dataclass
class ToolSchema:
    name: str
    description: str
    parameters: Dict[str, Any]


BLOCKED_PATTERNS: List[str] = [
    r"\bos\.system\b", r"\bos\.popen\b", r"\bshutil\.rmtree\b",
    r"\bsubprocess\.call\s*\(", r"\bsubprocess\.Popen\s*\(",
    r"\bsubprocess\.run\s*\([^)]*shell\s*=\s*True",
    r"\beval\s*\(", r"\bexec\s*\(", r"\b__import__\s*\(",
    r"\bsocket\.", r"\burllib\.", r"\brequests\.", r"\bhttpx\.",
]


class CodeSandboxTool:
    """
    MCP-Style Code Sandbox — runs Python in isolated subprocess.
    Blocks unsafe patterns before execution.
    """

    @classmethod
    def validate_code(cls, code: str) -> Optional[str]:
        for p in BLOCKED_PATTERNS:
            if re.search(p, code):
                return f"Blocked: {p}"
        return None

    @classmethod
    def run(cls, code: str, timeout_seconds: int = 15) -> Dict[str, Any]:
        violation = cls.validate_code(code)
        if violation:
            return {"success": False, "stdout": "", "blocked": True,
                    "stderr": f"SECURITY_VIOLATION: {violation}", "exit_code": -1}

        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".py", delete=False, encoding="utf-8"
        ) as tmp:
            tmp.write(code)
            tmp_path = tmp.name
        try:
            result = subprocess.run(
                [sys.executable, tmp_path],
                capture_output=True, text=True, timeout=timeout_seconds,
                cwd=tempfile.gettempdir(),
                env={"PYTHONIOENCODING": "utf-8", "PATH": os.environ.get("PATH", "")},
            )
            return {"success": result.returncode == 0, "stdout": result.stdout,
                    "stderr": result.stderr, "exit_code": result.returncode, "blocked": False}
        except subprocess.TimeoutExpired:
            return {"success": False, "stdout": "", "blocked": False,
                    "stderr": f"Timeout after {timeout_seconds}s", "exit_code": -2}
        except Exception as exc:
            return {"success": False, "stdout": "", "blocked": False,
                    "stderr": str(exc), "exit_code": -3}
        finally:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


class KnowledgeQueryTool:
    """
    MCP-Style Knowledge Query — TF-IDF cosine similarity over policy documents.
    Pure stdlib, no external ML dependencies.
    """

    _STOPWORDS = frozenset(
        "a an the is are was were be been being have has had do does did "
        "will would shall should may might must can could of in to for on "
        "with at by from as into through during before after and or but not "
        "no nor so yet both either neither each every all any few more most "
        "other some such than too very it its this that these those".split()
    )

    @classmethod
    def _tok(cls, text: str) -> List[str]:
        return [t for t in re.findall(r"[a-z0-9_]+", text.lower())
                if t not in cls._STOPWORDS and len(t) > 1]

    @classmethod
    def _tfidf(cls, tokens: List[str], df: Counter, n: int) -> Dict[str, float]:
        tf = Counter(tokens)
        total = max(len(tokens), 1)
        return {t: (c / total) * (math.log((1 + n) / (1 + df[t])) + 1.0)
                for t, c in tf.items()}

    @staticmethod
    def _cos(a: Dict[str, float], b: Dict[str, float]) -> float:
        common = set(a) & set(b)
        dot = sum(a[k] * b[k] for k in common)
        ma = math.sqrt(sum(v * v for v in a.values()))
        mb = math.sqrt(sum(v * v for v in b.values()))
        return dot / (ma * mb) if ma and mb else 0.0

    @classmethod
    def query(cls, query: str, top_k: int = 3,
              docs: Optional[List[Dict[str, str]]] = None) -> Dict[str, Any]:
        docs = docs or POLICY_DOCUMENTS
        all_tok = [cls._tok(d["title"] + " " + d["text"]) for d in docs]
        df: Counter = Counter()
        for tok in all_tok:
            df.update(set(tok))
        q_vec = cls._tfidf(cls._tok(query), df, len(docs))
        scored = [
            (cls._cos(q_vec, cls._tfidf(tok, df, len(docs))), doc)
            for tok, doc in zip(all_tok, docs)
        ]
        scored.sort(key=lambda x: x[0], reverse=True)
        return {
            "query": query,
            "results": [{"document_id": d["id"], "title": d["title"],
                         "text": d["text"], "similarity": round(s, 4)}
                        for s, d in scored[:top_k] if s > 0.0],
        }


# ---------------------------------------------------------------------------
# LLM mock — rule-based, demonstrates learning trajectory
# ---------------------------------------------------------------------------


def _has_timestamp_validation(code: str) -> bool:
    return bool(
        re.search(r"['\"]timestamp['\"]", code)
        and re.search(r"(missing|not in|KeyError|get\s*\(\s*['\"]timestamp)", code, re.I)
    )


def _has_audit_logging(code: str) -> bool:
    return bool(re.search(r"(AUDIT|audit|record.count|pass.fail|timestamp_range)", code, re.I))


def generate_validation_script(objective: str, tips: List[str], attempt: int) -> str:
    has_ts_tip = any("timestamp" in t.lower() for t in tips)

    if not has_ts_tip:
        return textwrap.dedent(f"""\
            \"\"\"
            Database validation script -- Attempt {attempt} (NON-CONFORMING DRAFT)
            Objective: {objective}
            WARNING: Missing 'timestamp' field check -- violates data-retention-001!
            \"\"\"

            def validate_records(records):
                \"\"\"MISSING timestamp check (violates data-retention-001).\"\"\"
                valid = []
                for rec in records:
                    if "value" not in rec:
                        raise ValueError(f"Missing 'value': {{rec}}")
                    valid.append(rec["value"])   # silently skips missing timestamps
                total = sum(valid)
                print(f"Processed {{len(valid)}} records, total={{total}}")
                return total


            if __name__ == "__main__":
                sample = [{{"value": 10}}, {{"value": 20, "timestamp": "2026-01-01T00:00:00Z"}}]
                validate_records(sample)
        """).strip()

    tips_block = "\n".join(f"# TIP ({i+1}): {t}" for i, t in enumerate(tips))
    return textwrap.dedent(f"""\
        \"\"\"
        Database validation script -- Attempt {attempt} (POLICY-COMPLIANT VERSION)
        Objective: {objective}

        Procedural Memory Constraints:
        {tips_block}
        \"\"\"

        def validate_records(records):
            \"\"\"
            Validate citizen grievance records.
            - Mandatory 'timestamp' field check  [data-retention-001]
            - Structured AUDIT log to stdout     [audit-logging-003]
            \"\"\"
            valid_values, rejected, timestamps = [], 0, []
            for rec in records:
                if "timestamp" not in rec:        # mandatory: data-retention-001
                    rejected += 1
                    print(f"REJECT: missing 'timestamp': {{rec}}")
                    continue
                if "value" not in rec:
                    raise ValueError(f"Missing 'value': {{rec}}")
                valid_values.append(rec["value"])
                timestamps.append(rec["timestamp"])
            total = sum(valid_values)
            ts_range = f"{{min(timestamps)}} .. {{max(timestamps)}}" if timestamps else "N/A"
            status = "PASS" if rejected == 0 else "PARTIAL"
            print(f"AUDIT: record_count={{len(valid_values)}}, rejected={{rejected}}, "
                  f"timestamp_range={{ts_range}}, status={{status}}")  # audit-logging-003
            print(f"Result: validated={{len(valid_values)}}, total={{total}}")
            return total


        if __name__ == "__main__":
            sample = [
                {{"value": 10, "timestamp": "2026-01-01T00:00:00Z"}},
                {{"value": 20, "timestamp": "2026-02-01T12:00:00Z"}},
            ]
            validate_records(sample)
    """).strip()


def generate_test_harness(code: str, strict: bool = True) -> str:
    base = """


# -- Inline tests --
def _run_tests():
    errors = []
    try:
        result = validate_records([
            {"value": 10, "timestamp": "2026-01-01T00:00:00Z"},
            {"value": 20, "timestamp": "2026-02-01T12:00:00Z"},
        ])
        if result != 30:
            errors.append(f"Expected sum=30, got {result}")
    except Exception as e:
        errors.append(f"Valid records failed: {e}")
"""
    strict_test = """    try:
        result = validate_records([{"value": 5}])
        if result != 0:
            errors.append("Expected sum=0 when all records lack timestamp")
    except Exception as e:
        errors.append(f"Should not raise on missing timestamp: {e}")
"""
    footer = """    if errors:
        print("TEST_FAILURE:")
        for err in errors:
            print(f"  FAIL: {err}")
        raise SystemExit(1)
    print("ALL_TESTS_PASSED")

_run_tests()
"""
    return code + base + (strict_test if strict else "") + footer


def synthesize_strategy_tip(task_desc: str, feedback: str, trajectory: str) -> str:
    fb = feedback.lower()
    if "timestamp" in fb:
        return ("Always verify that input records have a 'timestamp' field before "
                "running calculations. Reject records missing timestamps with an explicit "
                "error rather than silently processing them. [Ref: data-retention-001]")
    if "audit" in fb or "log" in fb:
        return ("Emit structured AUDIT logs to stdout: record count, timestamp range, "
                "pass/fail status. [Ref: audit-logging-003]")
    if "sandbox" in fb or "unsafe" in fb:
        return ("Never use os.system, shutil.rmtree, or subprocess with shell=True. "
                "[Ref: sandbox-safety-002]")
    if "pii" in fb or "hash" in fb:
        return ("Hash citizen name/ID fields with SHA-256 before processing. "
                "[Ref: pii-scrubbing-005]")
    if "sla" in fb or "deadline" in fb:
        return ("SLA records must include both creation timestamp and sla_deadline. "
                "[Ref: sla-compliance-004]")
    return (f"When working on '{task_desc[:60]}': {feedback.strip()[:200]}. "
            "Apply this constraint before the next HITL submission.")


# ---------------------------------------------------------------------------
# Agent result
# ---------------------------------------------------------------------------


@dataclass
class AgentResult:
    success: bool
    output: str
    artifacts: Dict[str, Any] = field(default_factory=dict)
    audit_log: str = ""


# ---------------------------------------------------------------------------
# Software Agent (ReAct)
# ---------------------------------------------------------------------------


class SoftwareAgent:
    AGENT_TYPE = "software"
    KEYWORDS = ["validation", "database", "timestamp", "script", "code", "citizen"]

    def __init__(self, db: DatabaseManager) -> None:
        self.db = db
        self.sandbox = CodeSandboxTool

    async def run(self, task_id: str, description: str, payload: Dict[str, Any]) -> AgentResult:
        tips = self.db.get_relevant_tips(self.KEYWORDS)
        attempt_start = payload.get("attempt", 1)
        strict = bool(tips)
        trajectory: List[str] = []
        code = ""
        final: Dict[str, Any] = {}

        for try_num in range(attempt_start, attempt_start + MAX_SOFTWARE_ATTEMPTS):
            self.db.log_event(task_id, "SW_THINK",
                f"Attempt {try_num}: generating code ({len(tips)} tips injected)")
            code = generate_validation_script(description, tips, try_num)
            test_code = generate_test_harness(code, strict=strict)

            self.db.log_event(task_id, "SW_ACT",
                f"Running {len(test_code.splitlines())} lines in sandbox")
            final = await asyncio.to_thread(self.sandbox.run, test_code, 15)

            trajectory.append(
                f"Attempt {try_num}: exit={final['exit_code']} | "
                f"stdout={repr(final['stdout'][:100])}"
            )
            if final["success"]:
                self.db.log_event(task_id, "SW_OBSERVE", f"PASSED on attempt {try_num}")
                return AgentResult(
                    success=True, output=code,
                    artifacts={"code": code,
                                "sandbox_stdout": final["stdout"][:400],
                                "sandbox_stderr": final["stderr"][:400],
                                "attempts": try_num, "tips_applied": tips},
                    audit_log="\n".join(trajectory),
                )
            self.db.log_event(task_id, "SW_OBSERVE",
                f"Attempt {try_num} FAILED -- retry")

        return AgentResult(
            success=False, output=code,
            artifacts={"code": code,
                        "attempts": attempt_start + MAX_SOFTWARE_ATTEMPTS - 1,
                        "sandbox_stdout": final.get("stdout", ""),
                        "sandbox_stderr": final.get("stderr", "")},
            audit_log="\n".join(trajectory),
        )


# ---------------------------------------------------------------------------
# Governance Agent (ReAct)
# ---------------------------------------------------------------------------


class GovernanceAgent:
    AGENT_TYPE = "governance"

    def __init__(self, db: DatabaseManager) -> None:
        self.db = db
        self.knowledge = KnowledgeQueryTool

    async def run(self, task_id: str, description: str, payload: Dict[str, Any]) -> AgentResult:
        code = payload.get("code", "")
        query = f"database validation timestamp audit logging safety {description}"
        self.db.log_event(task_id, "GOV_THINK", f"Policy query: {query[:80]}")

        kr = await asyncio.to_thread(self.knowledge.query, query, 4)
        top_docs = kr["results"]
        self.db.log_event(task_id, "GOV_ACT", f"Knowledge query: {len(top_docs)} docs matched")

        violations: List[str] = []
        warnings_list: List[str] = []

        if not _has_timestamp_validation(code):
            violations.append(
                "POLICY_VIOLATION [data-retention-001]: "
                "Missing mandatory 'timestamp' field verification.")
        if not _has_audit_logging(code):
            violations.append(
                "POLICY_VIOLATION [audit-logging-003]: "
                "Missing structured AUDIT log output.")
        sandbox_issue = CodeSandboxTool.validate_code(code)
        if sandbox_issue:
            violations.append(f"POLICY_VIOLATION [sandbox-safety-002]: {sandbox_issue}")
        if violations:
            warnings_list.append("Consider adding SLA deadline fields per sla-compliance-004.")

        self.db.log_event(task_id, "GOV_OBSERVE",
            "COMPLIANT" if not violations else f"{len(violations)} VIOLATION(S)")

        lines = ["=" * 60,
                 "   SUTRADHAR GOVERNANCE AUDIT REPORT",
                 "=" * 60,
                 f"Task:    {task_id}",
                 f"Session: {SESSION_ID}",
                 "",
                 "-- Matched Policies " + "-" * 40]
        for doc in top_docs:
            lines.append(f"  * [{doc['document_id']}] {doc['title']} (sim={doc['similarity']:.3f})")
        lines.append("")
        if violations:
            lines.append("-- VIOLATIONS " + "-" * 46)
            for v in violations:
                lines.append(f"  FAIL: {v}")
        else:
            lines.append("-- RESULT: COMPLIANT -- zero violations " + "-" * 21)
        if warnings_list:
            lines += ["", "-- WARNINGS " + "-" * 48]
            lines += [f"  WARN: {w}" for w in warnings_list]

        audit_log = "\n".join(lines)
        passed = not violations

        return AgentResult(
            success=passed, output=audit_log,
            artifacts={"violations": violations, "warnings": warnings_list,
                        "policy_matches": top_docs, "compliant": passed,
                        "audit_report": audit_log},
            audit_log=audit_log,
        )


# ---------------------------------------------------------------------------
# Global Planner
# ---------------------------------------------------------------------------


class GlobalPlanner:
    _TEMPLATES = {
        "db_validation": [
            {"task_id": "plan-{r}", "description": "Decompose objective and prepare execution plan",
             "agent_type": "planner", "dependencies": []},
            {"task_id": "code-{r}", "description": "Generate and sandbox-test database validation script",
             "agent_type": "software", "dependencies": ["plan-{r}"]},
            {"task_id": "govern-{r}", "description": "Audit generated code against governance policies",
             "agent_type": "governance", "dependencies": ["code-{r}"]},
        ],
    }

    def __init__(self, db: DatabaseManager) -> None:
        self.db = db

    def plan(self, objective: str) -> str:
        r = uuid.uuid4().hex[:8]
        tips = self.db.get_relevant_tips(["validation", "database", "timestamp", "citizen"])
        specs = self._TEMPLATES["db_validation"]
        for spec in specs:
            tid = spec["task_id"].format(r=r)
            deps = [d.format(r=r) for d in spec["dependencies"]]
            pl: Dict[str, Any] = {"objective": objective, "run_id": r, "attempt": 1}
            if spec["agent_type"] == "planner":
                pl["strategy_tips"] = tips
                pl["plan"] = [s["task_id"].format(r=r) for s in specs[1:]]
            self.db.upsert_task(tid, spec["description"], spec["agent_type"],
                                deps, "pending", pl)
            self.db.log_event(tid, "TASK_CREATED", f"agent={spec['agent_type']}, deps={deps}")
        logger.info("DAG planned: run_id=%s, tasks=%d, tips=%d", r, len(specs), len(tips))
        return r


# ---------------------------------------------------------------------------
# Async Conductor
# ---------------------------------------------------------------------------


class Conductor:
    def __init__(self, db: Optional[DatabaseManager] = None) -> None:
        self.db = db or DatabaseManager()
        self.planner = GlobalPlanner(self.db)
        self.sw = SoftwareAgent(self.db)
        self.gov = GovernanceAgent(self.db)
        self._running = False
        self._task: Optional[asyncio.Task] = None
        self._active_run_id: Optional[str] = None

    @property
    def is_running(self) -> bool:
        return self._running

    @property
    def active_run_id(self) -> Optional[str]:
        return self._active_run_id

    async def start_objective(self, objective: str) -> str:
        if self._running:
            raise RuntimeError("Conductor already running.")
        run_id = self.planner.plan(objective)
        self._active_run_id = run_id
        self._running = True
        self._task = asyncio.create_task(self._loop(run_id))
        return run_id

    async def _loop(self, run_id: str) -> None:
        try:
            while True:
                all_tasks = self.db.get_all_tasks()
                run_tasks = [t for t in all_tasks if run_id in t["task_id"]]
                if not run_tasks:
                    break
                pending = [t for t in run_tasks if t["status"] == "pending"]
                non_plan = [t for t in run_tasks if t["agent_type"] != "planner"]
                if not pending and all(t["status"] in ("approved", "rejected") for t in non_plan):
                    break
                ready = [t for t in pending if self._deps_met(t, run_tasks)]
                if ready:
                    await asyncio.gather(*(self._exec(t) for t in ready), return_exceptions=True)
                await asyncio.sleep(HITL_POLL_INTERVAL)
        except Exception:
            logger.exception("Conductor loop error for run %s", run_id)
        finally:
            self._running = False

    def _deps_met(self, task: Dict, all_tasks: List[Dict]) -> bool:
        tm = {t["task_id"]: t for t in all_tasks}
        return all((d := tm.get(did)) is not None and d["status"] == "approved"
                   for did in task["dependencies"])

    async def _exec(self, task: Dict[str, Any]) -> None:
        tid, atype = task["task_id"], task["agent_type"]
        self.db.update_task_status(tid, "running")
        self.db.log_event(tid, "TASK_START", f"agent={atype}")
        try:
            if atype == "planner":
                await self._run_planner(task)
            elif atype == "software":
                await self._run_software(task)
            elif atype == "governance":
                await self._run_governance(task)
        except Exception as exc:
            self.db.update_task_output(tid, f"EXECUTION_ERROR: {exc}")
            self.db.update_task_status(tid, "rejected")

    async def _run_planner(self, task: Dict) -> None:
        tid = task["task_id"]
        tips = task["payload"].get("strategy_tips", [])
        out = json.dumps({"status": "plan_ready",
                          "injected_strategy_tips": tips,
                          "planned_at": datetime.now(timezone.utc).isoformat()}, indent=2)
        self.db.update_task_output(tid, out)
        self.db.update_task_status(tid, "approved")
        self.db.log_event(tid, "PLANNER_DONE", f"Auto-approved. {len(tips)} tips injected.")

    async def _run_software(self, task: Dict) -> None:
        tid = task["task_id"]
        result = await self.sw.run(tid, task["description"], task["payload"])
        out = json.dumps({
            "code": result.artifacts.get("code", ""),
            "audit_log": result.audit_log,
            "sandbox_stdout": result.artifacts.get("sandbox_stdout", ""),
            "sandbox_stderr": result.artifacts.get("sandbox_stderr", ""),
            "success": result.success,
            "attempts": result.artifacts.get("attempts", 1),
            "tips_applied": result.artifacts.get("tips_applied", []),
        }, indent=2)
        self.db.update_task_output(tid, out)
        if not result.success:
            self.db.update_task_status(tid, "rejected")
            self.db.log_event(tid, "SW_FAILED", "All attempts exhausted")
            return
        self.db.log_event(tid, "HITL_GATE", "Code ready -- blocked for human review")
        await self._hitl_gate(tid)

    async def _run_governance(self, task: Dict) -> None:
        tid = task["task_id"]
        code = ""
        for dep_id in task["dependencies"]:
            dep = self.db.get_task(dep_id)
            if dep and dep["agent_type"] == "software":
                try:
                    code = json.loads(dep["output"]).get("code", "")
                except Exception:
                    code = dep["output"]
                break
        result = await self.gov.run(tid, task["description"], {**task["payload"], "code": code})
        out = json.dumps({"audit_log": result.audit_log,
                          "violations": result.artifacts.get("violations", []),
                          "warnings":   result.artifacts.get("warnings", []),
                          "compliant":  result.artifacts.get("compliant", False),
                          "policy_matches": result.artifacts.get("policy_matches", [])}, indent=2)
        self.db.update_task_output(tid, out)
        if not result.success:
            self.db.update_task_status(tid, "rejected")
            self.db.log_event(tid, "GOV_REJECT",
                f"{len(result.artifacts.get('violations',[]))} violations -- auto-rejected")
            return
        self.db.log_event(tid, "HITL_GATE", "Governance PASSED -- blocked for sign-off")
        await self._hitl_gate(tid)

    async def _hitl_gate(self, task_id: str) -> None:
        self.db.update_task_status(task_id, "provisional")
        while True:
            await asyncio.sleep(HITL_POLL_INTERVAL)
            t = self.db.get_task(task_id)
            if not t:
                return
            if t["status"] == "approved":
                self.db.log_event(task_id, "HITL_APPROVED", "Human approved")
                return
            if t["status"] == "rejected":
                self.db.log_event(task_id, "HITL_REJECTED", "Human rejected -- learning")
                await self._handle_rejection(task_id, t)
                return

    async def _handle_rejection(self, task_id: str, task: Dict) -> None:
        payload = task["payload"]
        feedback = payload.get("rejection_feedback", "").strip()
        if feedback:
            tip = synthesize_strategy_tip(task["description"], feedback, task["output"])
            tip_id = self.db.add_strategy_tip(
                f"{task['agent_type']}:{task['description'][:80]}", tip)
            self.db.log_event(task_id, "MEMORY_TIP", f"Tip #{tip_id} stored in procedural_memory")
        if task["agent_type"] == "software":
            new_pl = {**payload, "attempt": payload.get("attempt", 1) + 1,
                      "rejection_feedback": ""}
            self.db.update_task_payload(task_id, new_pl)
            self.db.update_task_output(task_id, "")
            self.db.update_task_status(task_id, "pending")
            self.db.log_event(task_id, "TASK_REQUEUED",
                f"Re-queued for attempt {new_pl['attempt']}")

    async def wait_for_completion(self, timeout: float = 600.0) -> bool:
        if not self._task:
            return True
        try:
            await asyncio.wait_for(self._task, timeout=timeout)
            return True
        except asyncio.TimeoutError:
            return False

    def stop(self) -> None:
        self._running = False
        if self._task and not self._task.done():
            self._task.cancel()


# ---------------------------------------------------------------------------
# Streamlit-compatible HITL helpers (kept for backwards compatibility)
# ---------------------------------------------------------------------------


def approve_task(task_id: str, db: Optional[DatabaseManager] = None) -> bool:
    db = db or DatabaseManager()
    t = db.get_task(task_id)
    if not t or t["status"] != "provisional":
        return False
    db.update_task_status(task_id, "approved")
    db.log_event(task_id, "HUMAN_APPROVE", "Task approved")
    return True


def reject_task(task_id: str, feedback: str, db: Optional[DatabaseManager] = None) -> bool:
    db = db or DatabaseManager()
    t = db.get_task(task_id)
    if not t or t["status"] != "provisional":
        return False
    db.update_task_payload(task_id, {**t["payload"], "rejection_feedback": feedback.strip()})
    db.update_task_status(task_id, "rejected")
    db.log_event(task_id, "HUMAN_REJECT", f"Rejected. Feedback: {feedback[:80]}")
    return True


def run_conductor_in_thread(objective: str, db: DatabaseManager) -> threading.Thread:
    def _target():
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        c = Conductor(db)
        try:
            loop.run_until_complete(c.start_objective(objective))
            loop.run_until_complete(c.wait_for_completion(timeout=600))
        except Exception as exc:
            logger.exception("Conductor thread error: %s", exc)
        finally:
            loop.close()
    t = threading.Thread(target=_target, daemon=True, name="sutradhar-conductor")
    t.start()
    return t


# ---------------------------------------------------------------------------
# Rich Terminal UI helpers
# ---------------------------------------------------------------------------


STATUS_ICON = {
    "pending":     "[yellow]⏳[/yellow]",
    "running":     "[blue]⚡[/blue]",
    "provisional": "[magenta]🔐[/magenta]",
    "approved":    "[green]✅[/green]",
    "rejected":    "[red]❌[/red]",
}
STATUS_COLOR = {
    "pending": "yellow", "running": "bright_blue",
    "provisional": "magenta", "approved": "green", "rejected": "red",
}
AGENT_ICON = {"planner": "🗺 ", "software": "💻", "governance": "⚖ "}

LOG_COLOR = {
    "HITL_APPROVED": "green", "HUMAN_APPROVE": "green",
    "HITL_REJECTED": "red",   "HUMAN_REJECT":  "red",
    "HITL_GATE":     "magenta",
    "MEMORY_TIP":    "bright_magenta",
    "SW_THINK":      "bright_blue",
    "SW_OBSERVE":    "cyan",
    "GOV_OBSERVE":   "bright_cyan",
    "TASK_REQUEUED": "yellow",
    "PLANNER_DONE":  "green",
}


def _rich_dag_table(tasks: List[Dict], console: "Console") -> None:
    if not HAS_RICH:
        return
    t = Table(box=rich_box.ROUNDED, border_style="bright_black",
              title="[bold bright_magenta]TASK DAG[/]", title_justify="left",
              show_header=True, header_style="bold dim")
    t.add_column("Task ID",     style="dim cyan",  no_wrap=True, width=22)
    t.add_column("Agent",       style="dim",        width=12)
    t.add_column("Status",      width=14)
    t.add_column("Deps",        style="dim",        width=18)
    t.add_column("Description", style="dim white",  overflow="fold")
    for task in tasks:
        st = task["status"]
        color = STATUS_COLOR.get(st, "white")
        icon = STATUS_ICON.get(st, "")
        a_icon = AGENT_ICON.get(task["agent_type"], "")
        t.add_row(
            task["task_id"],
            f"{a_icon} {task['agent_type']}",
            f"[{color}]{icon} {st}[/{color}]",
            ", ".join(task["dependencies"]) or "--",
            task["description"][:55],
        )
    console.print(t)


def _rich_log_table(logs: List[Dict], console: "Console") -> None:
    if not HAS_RICH:
        return
    t = Table(box=rich_box.SIMPLE, border_style="bright_black",
              title="[bold bright_magenta]EXECUTION LOG[/]", title_justify="left",
              show_header=True, header_style="bold dim")
    t.add_column("Time",       style="dim",        width=10)
    t.add_column("Event",      width=18)
    t.add_column("Task",       style="dim cyan",   width=22)
    t.add_column("Message",    style="dim white",  overflow="fold")
    for log in reversed(logs):
        ev = log.get("event_type", "")
        color = LOG_COLOR.get(ev, "dim")
        t.add_row(
            log.get("timestamp", "")[:8],
            f"[{color}]{ev}[/{color}]",
            log.get("task_id", "")[:20],
            log.get("message", "")[:80],
        )
    console.print(t)


def _rich_memory_panel(tips: List[Dict], console: "Console") -> None:
    if not HAS_RICH:
        return
    if not tips:
        console.print(Panel("[dim]No strategy tips stored yet.[/]",
                            title="[bright_magenta]🧠 PROCEDURAL MEMORY[/]",
                            border_style="bright_black"))
        return
    lines = []
    for tip in tips[:5]:
        lines.append(
            f"[bright_magenta]#{tip['tip_id']}[/] [dim]({tip.get('created_at','')[:16]})[/]\n"
            f"  [white]{tip['strategy_instruction']}[/white]\n"
        )
    console.print(Panel("\n".join(lines),
                        title="[bright_magenta]🧠 PROCEDURAL MEMORY[/]",
                        border_style="bright_magenta"))


def _rich_hitl_panel(task: Dict, console: "Console") -> None:
    if not HAS_RICH:
        return
    output = {}
    try:
        output = json.loads(task["output"]) if task["output"] else {}
    except Exception:
        output = {"raw": task["output"]}

    console.print()
    console.print(Rule("[bold magenta]🔐 HUMAN-IN-THE-LOOP REVIEW[/]", style="magenta"))
    console.print(f"  [bright_cyan]Task:[/] [cyan]{task['task_id']}[/]  "
                  f"[dim]({task['agent_type']} agent)[/]")
    console.print(f"  [dim]{task['description']}[/]")
    console.print()

    # Code
    code = output.get("code", "")
    if code:
        attempts = output.get("attempts", 1)
        tips = output.get("tips_applied", [])
        sandbox_stdout = output.get("sandbox_stdout", "")
        console.print(f"  [bright_blue]Attempt:[/] #{attempts}  "
                      f"[bright_blue]Tips applied:[/] {len(tips)}  "
                      f"[bright_blue]Sandbox:[/] "
                      f"[{'green' if output.get('success') else 'red'}]"
                      f"{'PASS' if output.get('success') else 'FAIL'}[/]")
        console.print()
        console.print(Panel(Syntax(code, "python", theme="monokai",
                                    line_numbers=True, word_wrap=True),
                             title="[bright_blue]Generated Code[/]",
                             border_style="bright_blue"))
        if sandbox_stdout.strip():
            console.print(Panel(f"[dim]{sandbox_stdout.strip()[:500]}[/]",
                                 title="[blue]Sandbox stdout[/]",
                                 border_style="blue"))

    # Governance audit
    audit_log = output.get("audit_log", "")
    if audit_log:
        violations = output.get("violations", [])
        color = "red" if violations else "green"
        console.print(Panel(f"[dim]{audit_log[:800]}[/]",
                             title=f"[{color}]Governance Audit[/]",
                             border_style=color))

    # Decision prompt
    console.print()
    console.print(Panel(
        "[bright_white][A][/] [green]APPROVE[/] — accept this output and continue the DAG\n"
        "[bright_white][R][/] [red]REJECT[/]  — reject and provide feedback "
        "[dim](triggers closed-loop learning)[/]",
        title="[bold yellow]Your Decision[/]",
        border_style="yellow",
    ))


def _print_plain_status(tasks: List[Dict], logs: List[Dict],
                         tips: List[Dict], width: int = 72) -> None:
    """Fallback plain-text status when rich is not available."""
    sep = "=" * width
    print(f"\n{sep}")
    print("  TASK STATUS")
    print(sep)
    for t in tasks:
        icons = {"pending": "[PEND]", "running": "[RUN ]", "provisional": "[WAIT]",
                 "approved": "[OK  ]", "rejected": "[FAIL]"}
        icon = icons.get(t["status"], "[?   ]")
        print(f"  {icon} {t['task_id']:22s} {t['agent_type']:12s} {t['description'][:40]}")
    print(f"\n{sep}")
    print("  LAST 8 LOG EVENTS")
    print(sep)
    for log in reversed(logs[:8]):
        ts = log.get("timestamp", "")[:8]
        ev = log.get("event_type", "")
        tid = log.get("task_id", "")[:18]
        msg = log.get("message", "")[:60]
        print(f"  {ts} [{ev:<16}] {tid:<18} {msg}")
    if tips:
        print(f"\n{sep}")
        print("  PROCEDURAL MEMORY")
        print(sep)
        for tip in tips[:3]:
            print(f"  #{tip['tip_id']}: {tip['strategy_instruction'][:80]}")


def _print_plain_hitl(task: Dict) -> None:
    sep = "=" * 72
    output = {}
    try:
        output = json.loads(task["output"]) if task["output"] else {}
    except Exception:
        pass
    print(f"\n{sep}")
    print("  HUMAN REVIEW REQUIRED")
    print(sep)
    print(f"  Task:   {task['task_id']}")
    print(f"  Agent:  {task['agent_type']}")
    print(f"  Desc:   {task['description']}")
    code = output.get("code", "")
    if code:
        print(f"\n--- GENERATED CODE (attempt #{output.get('attempts',1)}) ---")
        for i, line in enumerate(code.splitlines()[:40], 1):
            print(f"  {i:3d}| {line}")
        if len(code.splitlines()) > 40:
            print("  ... (truncated)")
    audit = output.get("audit_log", "")
    if audit:
        print("\n--- GOVERNANCE AUDIT ---")
        for line in audit.splitlines()[:20]:
            print(f"  {line}")
    print(f"\n{sep}")
    print("  [A] APPROVE  |  [R] REJECT + provide feedback")
    print(f"{sep}")


# ---------------------------------------------------------------------------
# Interactive terminal HITL handler
# ---------------------------------------------------------------------------


async def _handle_hitl_interactive(
    task: Dict,
    db: DatabaseManager,
    console: Optional["Console"],
) -> None:
    """Display HITL review panel and prompt for approve/reject."""
    if HAS_RICH and console:
        _rich_hitl_panel(task, console)
        choice = await asyncio.to_thread(
            lambda: Prompt.ask("  [yellow]Your choice[/]",
                               choices=["A", "a", "R", "r"],
                               default="A").strip().upper()
        )
    else:
        _print_plain_hitl(task)
        choice = await asyncio.to_thread(
            lambda: input("  Choice [A/R]: ").strip().upper()
        )

    if choice == "A":
        approve_task(task["task_id"], db)
        if HAS_RICH and console:
            console.print(f"\n  [green]✅ Task [cyan]{task['task_id']}[/cyan] APPROVED "
                          f"-- orchestrator unblocked![/green]\n")
        else:
            print(f"\n  [OK] Task {task['task_id']} APPROVED -- orchestrator unblocked!\n")
    else:
        if HAS_RICH and console:
            feedback = await asyncio.to_thread(
                lambda: Prompt.ask(
                    "  [red]Feedback[/] [dim](mention 'timestamp' to trigger learning)[/]"
                )
            )
        else:
            feedback = await asyncio.to_thread(
                lambda: input("  Feedback (mention 'timestamp' to trigger learning): ")
            )

        reject_task(task["task_id"], feedback, db)

        if HAS_RICH and console:
            console.print(
                f"\n  [red]❌ Task [cyan]{task['task_id']}[/cyan] REJECTED.[/red]\n"
                f"  [magenta]⚡ Synthesizing strategy tip from your feedback...[/magenta]\n"
            )
        else:
            print(f"\n  [FAIL] Task {task['task_id']} REJECTED. Synthesizing strategy tip...")


# ---------------------------------------------------------------------------
# Terminal Dashboard Runner
# ---------------------------------------------------------------------------


async def run_terminal(objective: str, fresh_start: bool = True) -> None:
    """
    Full interactive terminal orchestration session.

    Flow:
      1. Print welcome banner
      2. Start Conductor in same asyncio event loop
      3. Monitor loop: refresh status + handle HITL interactively
      4. Print final summary
    """
    db = DatabaseManager()
    if fresh_start:
        db.reset_all()

    console = Console(highlight=False) if HAS_RICH else None

    # ── Welcome banner ────────────────────────────────────────────────────
    if HAS_RICH and console:
        console.print()
        console.print(Panel(
            f"[bold bright_magenta]SUTRADHAR (सूत्रधार)[/]\n"
            f"[dim]Cross-domain Multi-Agent Orchestration Framework[/]\n\n"
            f"[bright_white]Session:[/] [cyan]{SESSION_ID}[/]\n"
            f"[bright_white]Database:[/] [dim]{DB_PATH}[/]\n"
            f"[bright_white]Agents:[/] Software (ReAct) + Governance (ReAct)\n"
            f"[bright_white]Tools:[/] CodeSandbox (MCP) + KnowledgeQuery (TF-IDF)",
            title="[bold bright_magenta]🎭  Multi-Agent Terminal[/]",
            border_style="bright_magenta",
            padding=(1, 3),
        ))
        console.print(Panel(
            f"[bright_white]{objective}[/]",
            title="[bold yellow]🎯 OBJECTIVE[/]",
            border_style="yellow",
        ))
        console.print()
    else:
        w = 72
        print("=" * w)
        print("  SUTRADHAR -- Multi-Agent Orchestration Framework (Terminal Mode)")
        print("=" * w)
        print(f"  Session:  {SESSION_ID}")
        print(f"  Database: {DB_PATH}")
        print(f"\n  OBJECTIVE: {objective}\n")

    # ── Start conductor ───────────────────────────────────────────────────
    conductor = Conductor(db)
    run_id = await conductor.start_objective(objective)

    if HAS_RICH and console:
        console.print(f"[dim]  Run ID: {run_id}  |  Conductor started...[/]\n")
    else:
        print(f"  Run ID: {run_id}  -- Conductor started...\n")

    handled: set = set()   # task_ids we've already shown HITL for
    last_refresh = 0.0

    # ── Monitor loop ──────────────────────────────────────────────────────
    while True:
        tasks  = db.get_all_tasks()
        run_tasks = [t for t in tasks if run_id in t["task_id"]]
        logs   = db.get_recent_logs(limit=12)
        tips   = db.get_all_tips()

        # Periodic status refresh (every 3 seconds)
        now = time.monotonic()
        if now - last_refresh >= 3.0:
            last_refresh = now
            if HAS_RICH and console:
                console.rule("[dim]STATUS UPDATE[/]", style="bright_black")
                _rich_dag_table(run_tasks, console)
                _rich_log_table(logs, console)
                _rich_memory_panel(tips, console)
            else:
                _print_plain_status(run_tasks, logs, tips)

        # Check for provisional tasks needing HITL
        provisional = [t for t in run_tasks
                       if t["status"] == "provisional"
                       and t["task_id"] not in handled]

        for task in provisional:
            handled.add(task["task_id"])
            await _handle_hitl_interactive(task, db, console)

        # Check exit condition
        non_plan = [t for t in run_tasks if t["agent_type"] != "planner"]
        all_terminal = non_plan and all(t["status"] in ("approved", "rejected") for t in non_plan)

        if all_terminal and not conductor.is_running:
            break

        if not conductor.is_running and not provisional:
            # Conductor stopped unexpectedly -- wait a moment then bail
            await asyncio.sleep(1)
            if not conductor.is_running:
                break

        await asyncio.sleep(0.5)

    # ── Final summary ─────────────────────────────────────────────────────
    tasks = db.get_all_tasks()
    run_tasks = [t for t in tasks if run_id in t["task_id"]]
    tips  = db.get_all_tips()

    if HAS_RICH and console:
        console.print()
        console.rule("[bold green]RUN COMPLETE[/]", style="green")

        # Final DAG
        t = Table(box=rich_box.DOUBLE, border_style="bright_black",
                  title="[bold green]Final Task States[/]", title_justify="left",
                  show_header=True, header_style="bold dim")
        t.add_column("Task",   style="cyan",  width=22)
        t.add_column("Agent",  width=12)
        t.add_column("Status", width=14)
        t.add_column("Description")
        for task in run_tasks:
            st = task["status"]
            color = STATUS_COLOR.get(st, "white")
            t.add_row(task["task_id"],
                      f"{AGENT_ICON.get(task['agent_type'],'')} {task['agent_type']}",
                      f"[{color}]{STATUS_ICON.get(st,'')} {st}[/{color}]",
                      task["description"][:55])
        console.print(t)

        if tips:
            console.print()
            _rich_memory_panel(tips, console)

        console.print()
        console.print(Panel(
            "[green]Orchestration run finished.[/]\n"
            f"[dim]Tasks: {len(run_tasks)}  "
            f"| Approved: {sum(1 for t in run_tasks if t['status']=='approved')}  "
            f"| Rejected: {sum(1 for t in run_tasks if t['status']=='rejected')}  "
            f"| Tips stored: {len(tips)}[/]",
            border_style="green",
        ))
    else:
        print("\n" + "=" * 72)
        print("  RUN COMPLETE -- Final Task States")
        print("=" * 72)
        icons = {"approved": "OK  ", "rejected": "FAIL", "provisional": "WAIT"}
        for task in run_tasks:
            icon = icons.get(task["status"], "    ")
            print(f"  [{icon}] {task['task_id']:22s} {task['agent_type']:12s} "
                  f"{task['description'][:40]}")
        if tips:
            print("\n  PROCEDURAL MEMORY TIPS:")
            for tip in tips:
                print(f"  #{tip['tip_id']}: {tip['strategy_instruction'][:80]}...")


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def main() -> None:
    """Interactive terminal entry point with objective selection."""
    if HAS_RICH:
        console = Console()
        console.print()
        console.print("[bold bright_magenta]🎭  SUTRADHAR — Terminal Orchestrator[/]")
        console.print("[dim]  Type your objective or press Enter for the default demo.[/]\n")
        objective = Prompt.ask(
            "  [yellow]Objective[/]",
            default="Build a database validation script for citizen grievance records",
        ).strip()
        fresh = Confirm.ask("  [dim]Reset database and start fresh?[/]", default=True)
    else:
        print("\n  SUTRADHAR -- Terminal Orchestrator")
        print("  Press Enter to use default objective.\n")
        objective = input("  Objective: ").strip()
        if not objective:
            objective = "Build a database validation script for citizen grievance records"
        ans = input("  Reset database? [Y/n]: ").strip().lower()
        fresh = ans != "n"

    asyncio.run(run_terminal(objective, fresh_start=fresh))


if __name__ == "__main__":
    main()
