-- =====================================================================
-- Migrare KAN-40: eliberarea anticipată a unei rezervări.
--   * audit_event_type: booking_released_early (intrarea din jurnal).
-- Ora eliberării se păstrează în coloana existentă `bookings.early_released_at`.
-- Rulează în pgAdmin 4 -> Query Tool pe baza `db_campus_sports`.
-- Poate fi rulată de mai multe ori fără erori.
-- =====================================================================

ALTER TYPE audit_event_type ADD VALUE IF NOT EXISTS 'booking_released_early';
