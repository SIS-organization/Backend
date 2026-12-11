-- =====================================================================
-- Migrare KAN-52: preferințele de notificare ale utilizatorilor.
--   * tabela notification_preferences: e-mailul pornit / oprit, global și pe
--     categorii (un rând per utilizator, creat la prima salvare);
--   * triggerul pentru updated_at.
-- Utilizatorii existenți nu au rând: primesc valorile implicite (e-mail pornit).
-- Rulează în pgAdmin 4 -> Query Tool pe baza `db_campus_sports`.
-- Poate fi rulată de mai multe ori fără erori.
-- =====================================================================

CREATE TABLE IF NOT EXISTS notification_preferences (
    user_id                integer        PRIMARY KEY REFERENCES users (id) ON DELETE CASCADE,
    email_enabled          boolean        NOT NULL DEFAULT true,
    email_muted_categories varchar(40)[]  NOT NULL DEFAULT '{}',
    created_at             timestamp      NOT NULL DEFAULT (now() AT TIME ZONE 'Europe/Bucharest'),
    updated_at             timestamp      NOT NULL DEFAULT (now() AT TIME ZONE 'Europe/Bucharest')
);

DROP TRIGGER IF EXISTS trg_notification_preferences_updated_at ON notification_preferences;
CREATE TRIGGER trg_notification_preferences_updated_at
    BEFORE UPDATE ON notification_preferences
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();
