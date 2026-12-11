-- =====================================================================
-- Migrare KAN-50: centrul de notificări al utilizatorului.
--   * indexul notificărilor necitite (numărul din insigna meniului se
--     calculează la fiecare pagină, deci trebuie să fie rapid).
-- Tabela `notifications` există deja; nu se schimbă nicio coloană.
-- Rulează în pgAdmin 4 -> Query Tool pe baza `db_campus_sports`.
-- Poate fi rulată de mai multe ori fără erori.
-- =====================================================================

CREATE INDEX IF NOT EXISTS ix_notifications_user_unread ON notifications (user_id)
    WHERE read_at IS NULL;
