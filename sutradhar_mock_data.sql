-- SUTRADHAR (सूत्रधार) — Mock Governance and Compliance SQL Seed Database
-- File: sutradhar_mock_data.sql
-- Use this file to pre-populate your local SQLite database (sutradhar.db)
-- This provides the Governance Specialist Agent with realistic policies to query.

-- 1. Create Municipal Policies Table (Used for Compliance & Policy Vector Mimic)
CREATE TABLE IF NOT EXISTS municipal_policies (
    policy_id TEXT PRIMARY KEY,
    section TEXT NOT NULL,
    title TEXT NOT NULL,
    content TEXT NOT NULL,
    risk_level TEXT NOT NULL,
    last_updated TEXT NOT NULL
);

-- 2. Create Core Framework Tables (If not already initialized by core script)
CREATE TABLE IF NOT EXISTS task_dag (
    task_id TEXT PRIMARY KEY,
    description TEXT NOT NULL,
    agent_type TEXT NOT NULL,
    dependencies TEXT, -- JSON array of task_ids
    status TEXT NOT NULL DEFAULT 'pending', -- pending, running, provisional, approved, rejected
    payload TEXT, -- JSON input
    output TEXT -- JSON or raw string output
);

CREATE TABLE IF NOT EXISTS procedural_memory (
    tip_id INTEGER PRIMARY KEY AUTOINCREMENT,
    trigger_context TEXT NOT NULL,
    strategy_instruction TEXT NOT NULL,
    provenance_session TEXT NOT NULL
);

-- 3. Seed Realistic Compliance Guidelines & SLA Mandates
INSERT OR REPLACE INTO municipal_policies (policy_id, section, title, content, risk_level, last_updated) VALUES 
(
    'POL_MUNI_001', 
    'Section 4.1', 
    'Grievance Record Fields Verification', 
    'All citizen grievance database modifications and pipeline executions must explicitly verify that the payload contains both a verified citizen ID (''id'') and an epoch timestamp (''timestamp''). Processing records without these fields violates the audit-line continuity of municipal records.', 
    'HIGH', 
    '2026-08-15'
),
(
    'POL_MUNI_002', 
    'Section 9.3', 
    'PII Scrubbing and Redaction Rules', 
    'Protected Personally Identifiable Information (PII) including specific patient IDs, names, and contact details must be scrubbed or hashed before sending to external model APIs or unsecure subprocess tools. Only hashed indexes are allowed in runtime telemetry logs.', 
    'CRITICAL', 
    '2026-06-20'
),
(
    'POL_MUNI_003', 
    'Section 12.5', 
    'High-Stakes Decision Isolation', 
    'Any execution node that performs database write actions, codebase modifications, or triggers financial calculations above $1,000 must transition to a ''provisional'' block state. A human supervisor must sign off via an authorized Streamlit queue before the task transitions to ''approved''.', 
    'CRITICAL', 
    '2026-08-01'
),
(
    'POL_MUNI_004', 
    'Section 18.2', 
    'Code Sandbox Subprocess Restrictions', 
    'Code generator agents running test suites in localized sandboxes are strictly prohibited from importing the ''os'' library for file removal, modifying environment variables outside the designated test harness, or issuing raw shell commands. Sandbox runs must return standardized stdout and exit codes.', 
    'HIGH', 
    '2026-07-10'
),
(
    'POL_MUNI_005', 
    'Section 22.4', 
    'EU AI Act High-Risk Model Auditing', 
    'For any workflow classified as high-risk under the EU AI Act (including healthcare queue automation and algorithmic public scheduling), the system must produce an append-only, cryptographic Merkle-tree transaction log representing model inputs, raw generated code, and human sign-off actions.', 
    'HIGH', 
    '2026-08-20'
);

-- 4. Seed Starting Trajectory-Informed Strategy Tips
-- This simulates starting your run with a few pre-learned guidelines from prior mock runs!
INSERT OR REPLACE INTO procedural_memory (tip_id, trigger_context, strategy_instruction, provenance_session) VALUES
(
    101, 
    'citizen_governance', 
    'Ensure that all citizen data records explicitly validate fields ''id'' and ''timestamp'' as required by Section 4.1 of the Municipal Policy code.', 
    'prior_mock_session_01'
),
(
    102, 
    'code_compilation', 
    'Do not attempt to import ''os'' or execute direct shell commands inside sandbox blocks; use isolated subprocess streams instead to pass validation tests.', 
    'prior_mock_session_02'
);
