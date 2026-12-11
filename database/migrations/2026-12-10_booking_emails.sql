-- =====================================================================
-- Migrare KAN-49: e-mailuri la confirmare, anulare și reminder.
--   * bookings.reminder_sent_at: momentul trimiterii reminderului
--     (NULL = încă netrimis), ca fiecare rezervare să primească unul singur;
--   * indexul rezervărilor active care încă așteaptă reminderul.
-- Rezervările deja începute sau trecute nu primesc reminder (procesul din
-- fundal caută doar rezervările care urmează să înceapă).
-- Rulează în pgAdmin 4 -> Query Tool pe baza `db_campus_sports`.
-- Poate fi rulată de mai multe ori fără erori.
-- =====================================================================

ALTER TABLE bookings ADD COLUMN IF NOT EXISTS reminder_sent_at timestamp;

CREATE INDEX IF NOT EXISTS ix_bookings_reminder_due ON bookings (start_time)
    WHERE status = 'confirmed' AND reminder_sent_at IS NULL;
