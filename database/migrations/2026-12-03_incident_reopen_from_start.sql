-- =====================================================================
-- Migrare: deblocarea anticipată (KAN-58) poate redeschide facilitatea chiar de la
-- începutul blocării (blocarea este ridicată în întregime, ex. înainte să înceapă).
-- Constrângerea `ck_incidents_reopen` accepta doar `reopened_from > start_time`;
-- acum acceptă și `reopened_from = start_time`.
-- Rulează DUPĂ 2026-12-03_admin_tables.sql, în pgAdmin 4 -> Query Tool pe baza
-- `db_campus_sports`. Poate fi rulată de mai multe ori fără erori.
-- =====================================================================

ALTER TABLE incidents DROP CONSTRAINT IF EXISTS ck_incidents_reopen;
ALTER TABLE incidents ADD CONSTRAINT ck_incidents_reopen CHECK (
    (status = 'reopened_early') = (reopened_at IS NOT NULL)
    AND (reopened_at IS NULL) = (reopened_from IS NULL)
    AND (reopened_at IS NULL) = (reopened_by_user_id IS NULL)
    AND (reopened_from IS NULL OR (reopened_from >= start_time AND reopened_from < end_time))
);
