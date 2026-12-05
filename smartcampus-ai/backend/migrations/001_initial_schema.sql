-- SmartCampus AI — Initial PostgreSQL Schema Migration (Idempotent)
-- Target: Supabase PostgreSQL 15+

DO $$
BEGIN
    CREATE TYPE complaintstatus AS ENUM (
        'SUBMITTED',
        'UNDER_REVIEW',
        'ASSIGNED',
        'IN_PROGRESS',
        'RESOLVED',
        'ESCALATED',
        'CLOSED'
    );
EXCEPTION
    WHEN duplicate_object THEN NULL;
END $$;

DO $$
BEGIN
    CREATE TYPE complaintpriority AS ENUM (
        'CRITICAL',
        'HIGH',
        'MEDIUM',
        'LOW'
    );
EXCEPTION
    WHEN duplicate_object THEN NULL;
END $$;

CREATE TABLE IF NOT EXISTS users (
    id VARCHAR(40) PRIMARY KEY,
    name VARCHAR(120) NOT NULL,
    email VARCHAR(160) NOT NULL UNIQUE,
    password_hash VARCHAR(256) NOT NULL,
    role VARCHAR(30) NOT NULL DEFAULT 'student',
    department VARCHAR(80),
    student_id VARCHAR(40),
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS ix_users_id ON users (id);
CREATE INDEX IF NOT EXISTS ix_users_email ON users (email);
CREATE INDEX IF NOT EXISTS ix_users_role ON users (role);

CREATE TABLE IF NOT EXISTS departments (
    id SERIAL PRIMARY KEY,
    name VARCHAR(100) NOT NULL UNIQUE,
    short_code VARCHAR(20) NOT NULL,
    open_tickets INTEGER DEFAULT 0,
    sla_percentage DOUBLE PRECISION DEFAULT 95.0,
    color VARCHAR(20) DEFAULT '#3B82F6',
    icon VARCHAR(10) DEFAULT '📋',
    default_assignee VARCHAR(100)
);

CREATE INDEX IF NOT EXISTS ix_departments_id ON departments (id);
CREATE INDEX IF NOT EXISTS ix_departments_name ON departments (name);

CREATE TABLE IF NOT EXISTS complaints (
    id VARCHAR(50) PRIMARY KEY,
    title VARCHAR(255) NOT NULL,
    description TEXT NOT NULL,
    category VARCHAR(100) NOT NULL,
    department VARCHAR(100) NOT NULL,
    building VARCHAR(150) NOT NULL,
    room VARCHAR(50),
    status complaintstatus NOT NULL DEFAULT 'SUBMITTED',
    priority complaintpriority NOT NULL DEFAULT 'MEDIUM',
    student_name VARCHAR(100) NOT NULL,
    student_id VARCHAR(50) NOT NULL,
    student_email VARCHAR(255) NOT NULL,
    assignee_name VARCHAR(100) DEFAULT 'Unassigned',
    assignee_email VARCHAR(255),
    upvotes INTEGER DEFAULT 1,
    ai_summary TEXT,
    ai_confidence INTEGER DEFAULT 90,
    sentiment VARCHAR(50) DEFAULT 'Neutral',
    predicted_eta VARCHAR(50) DEFAULT '~2 days',
    ai_action TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    department_id INTEGER REFERENCES departments(id)
);

CREATE INDEX IF NOT EXISTS ix_complaints_id ON complaints (id);
CREATE INDEX IF NOT EXISTS ix_complaints_category ON complaints (category);
CREATE INDEX IF NOT EXISTS ix_complaints_department ON complaints (department);
CREATE INDEX IF NOT EXISTS ix_complaints_status ON complaints (status);
CREATE INDEX IF NOT EXISTS ix_complaints_priority ON complaints (priority);
CREATE INDEX IF NOT EXISTS ix_complaints_created_at ON complaints (created_at);

CREATE TABLE IF NOT EXISTS complaint_timelines (
    id SERIAL PRIMARY KEY,
    complaint_id VARCHAR(50) NOT NULL REFERENCES complaints(id) ON DELETE CASCADE,
    title VARCHAR(100) NOT NULL,
    description TEXT NOT NULL,
    actor_name VARCHAR(100) DEFAULT 'System AI',
    actor_role VARCHAR(50) DEFAULT 'system',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS ix_complaint_timelines_id ON complaint_timelines (id);
CREATE INDEX IF NOT EXISTS ix_complaint_timelines_complaint_id ON complaint_timelines (complaint_id);

CREATE TABLE IF NOT EXISTS email_logs (
    id SERIAL PRIMARY KEY,
    recipient VARCHAR(255) NOT NULL,
    event_type VARCHAR(100) NOT NULL,
    complaint_id VARCHAR(50),
    subject VARCHAR(500) NOT NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'pending',
    failure_reason TEXT,
    retry_count INTEGER NOT NULL DEFAULT 0,
    sent_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS ix_email_logs_id ON email_logs (id);
CREATE INDEX IF NOT EXISTS ix_email_logs_recipient ON email_logs (recipient);
CREATE INDEX IF NOT EXISTS ix_email_logs_event_type ON email_logs (event_type);
CREATE INDEX IF NOT EXISTS ix_email_logs_complaint_id ON email_logs (complaint_id);
