-- =====================================================================
-- Migrare KAN-83: preferințele contului de administrator.
--   * admin_preferences: un rând per administrator (alertele pe e-mail pentru
--     incidente și anulări, notificările în platformă, raportul zilnic);
--     fără rând = valorile implicite (true, true, false);
--   * audit_event_type: preferences_updated.
-- Rapoartele (GET /admin/reports/...) doar citesc datele existente.
-- Rulează în pgAdmin 4 -> Query Tool pe baza `db_campus_sports`, DUPĂ
-- 2026-12-04_facility_admin.sql. Poate fi rulată de mai multe ori fără erori.
-- =====================================================================

ALTER TYPE audit_event_type ADD VALUE IF NOT EXISTS 'preferences_updated';

CREATE TABLE IF NOT EXISTS admin_preferences (
    user_id                           integer   PRIMARY KEY REFERENCES users (id) ON DELETE CASCADE,
    email_incidents_and_cancellations boolean   NOT NULL DEFAULT true,
    in_app_notifications              boolean   NOT NULL DEFAULT true,
    daily_activity_report             boolean   NOT NULL DEFAULT false,
    created_at                        timestamp NOT NULL DEFAULT (now() AT TIME ZONE 'Europe/Bucharest'),
    updated_at                        timestamp NOT NULL DEFAULT (now() AT TIME ZONE 'Europe/Bucharest')
);

DROP TRIGGER IF EXISTS trg_admin_preferences_updated_at ON admin_preferences;
CREATE TRIGGER trg_admin_preferences_updated_at
    BEFORE UPDATE ON admin_preferences FOR EACH ROW EXECUTE FUNCTION set_updated_at();
