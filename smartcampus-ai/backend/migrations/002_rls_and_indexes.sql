-- SmartCampus AI — RLS Policies, Foreign Keys, Revoked Tokens, and Query Indexes
-- Target: Supabase PostgreSQL 15+

-- 1. Server-side token revocation table (supports true logout & token invalidation)
CREATE TABLE IF NOT EXISTS revoked_tokens (
    jti VARCHAR(64) PRIMARY KEY,
    user_id VARCHAR(40) NOT NULL,
    expires_at TIMESTAMPTZ NOT NULL,
    revoked_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS ix_revoked_tokens_expires_at ON revoked_tokens (expires_at);

-- 2. Normalize complaints ownership with nullable FK to users(id)
ALTER TABLE complaints
    ADD COLUMN IF NOT EXISTS user_id VARCHAR(40) REFERENCES users(id) ON DELETE SET NULL;

-- 3. Justified indexes for foreign keys and high-frequency query patterns
CREATE INDEX IF NOT EXISTS ix_complaints_user_id ON complaints (user_id);
CREATE INDEX IF NOT EXISTS ix_complaints_department_id ON complaints (department_id);
CREATE INDEX IF NOT EXISTS ix_complaints_student_email ON complaints (student_email);
CREATE INDEX IF NOT EXISTS ix_complaints_status_created_at ON complaints (status, created_at DESC);
CREATE INDEX IF NOT EXISTS ix_complaints_student_email_created_at ON complaints (student_email, created_at DESC);
CREATE INDEX IF NOT EXISTS ix_email_logs_status ON email_logs (status);

-- 4. Enable Row Level Security (RLS) on ALL exposed tables in public schema
ALTER TABLE public.users ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.departments ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.complaints ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.complaint_timelines ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.email_logs ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.revoked_tokens ENABLE ROW LEVEL SECURITY;

-- 5. Least-privilege RLS policies (using TO authenticated, (select auth.uid()), and app_metadata.role)
-- USERS
DROP POLICY IF EXISTS "users_select_own_or_admin" ON public.users;
CREATE POLICY "users_select_own_or_admin" ON public.users
    FOR SELECT
    TO authenticated
    USING (
        id = ((select auth.uid())::text)
        OR email = ((select auth.jwt()) ->> 'email')
        OR (((select auth.jwt()) -> 'app_metadata' ->> 'role') = 'admin')
    );

DROP POLICY IF EXISTS "users_update_own_no_escalation" ON public.users;
CREATE POLICY "users_update_own_no_escalation" ON public.users
    FOR UPDATE
    TO authenticated
    USING (
        id = ((select auth.uid())::text)
        OR email = ((select auth.jwt()) ->> 'email')
    )
    WITH CHECK (
        (id = ((select auth.uid())::text) OR email = ((select auth.jwt()) ->> 'email'))
        AND role = (SELECT u.role FROM public.users u WHERE u.id = users.id)
        AND is_active = (SELECT u.is_active FROM public.users u WHERE u.id = users.id)
    );

-- DEPARTMENTS (read-only reference catalog for authenticated users)
DROP POLICY IF EXISTS "departments_select_authenticated" ON public.departments;
CREATE POLICY "departments_select_authenticated" ON public.departments
    FOR SELECT
    TO authenticated
    USING (true);

-- COMPLAINTS
DROP POLICY IF EXISTS "complaints_select_owner_or_staff" ON public.complaints;
CREATE POLICY "complaints_select_owner_or_staff" ON public.complaints
    FOR SELECT
    TO authenticated
    USING (
        user_id = ((select auth.uid())::text)
        OR student_email = ((select auth.jwt()) ->> 'email')
        OR (((select auth.jwt()) -> 'app_metadata' ->> 'role') IN ('staff', 'admin'))
    );

DROP POLICY IF EXISTS "complaints_insert_owner" ON public.complaints;
CREATE POLICY "complaints_insert_owner" ON public.complaints
    FOR INSERT
    TO authenticated
    WITH CHECK (
        student_email = ((select auth.jwt()) ->> 'email')
        AND (user_id IS NULL OR user_id = ((select auth.uid())::text))
    );

DROP POLICY IF EXISTS "complaints_update_staff_admin" ON public.complaints;
CREATE POLICY "complaints_update_staff_admin" ON public.complaints
    FOR UPDATE
    TO authenticated
    USING ((((select auth.jwt()) -> 'app_metadata' ->> 'role') IN ('staff', 'admin')))
    WITH CHECK ((((select auth.jwt()) -> 'app_metadata' ->> 'role') IN ('staff', 'admin')));

-- COMPLAINT TIMELINES
DROP POLICY IF EXISTS "timelines_select_owner_or_staff" ON public.complaint_timelines;
CREATE POLICY "timelines_select_owner_or_staff" ON public.complaint_timelines
    FOR SELECT
    TO authenticated
    USING (
        EXISTS (
            SELECT 1 FROM public.complaints c
            WHERE c.id = complaint_timelines.complaint_id
              AND (
                  c.user_id = ((select auth.uid())::text)
                  OR c.student_email = ((select auth.jwt()) ->> 'email')
                  OR (((select auth.jwt()) -> 'app_metadata' ->> 'role') IN ('staff', 'admin'))
              )
        )
    );

DROP POLICY IF EXISTS "timelines_insert_owner_or_staff" ON public.complaint_timelines;
CREATE POLICY "timelines_insert_owner_or_staff" ON public.complaint_timelines
    FOR INSERT
    TO authenticated
    WITH CHECK (
        (((select auth.jwt()) -> 'app_metadata' ->> 'role') IN ('staff', 'admin'))
        OR EXISTS (
            SELECT 1 FROM public.complaints c
            WHERE c.id = complaint_timelines.complaint_id
              AND (
                  c.user_id = ((select auth.uid())::text)
                  OR c.student_email = ((select auth.jwt()) ->> 'email')
              )
        )
    );

-- EMAIL_LOGS and REVOKED_TOKENS intentionally have ZERO policies for anon/authenticated
-- (deny-all via Data API; accessible only to privileged backend connections).
