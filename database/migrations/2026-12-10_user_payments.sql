-- =====================================================================
-- Migrare: plata rezervărilor de către utilizatori.
--   * bookings: price_tier și price (tariful și prețul fixate la creare);
--     rezervările existente primesc tariful după vechea regulă: studenții
--     `reduced` (erau „incluse”), ceilalți `full`; prețul rămâne necunoscut (NULL);
--   * payments: idempotency_key (antetul `Idempotency-Key` al plății reușite)
--     și indexul plăților care expiră.
-- Rulează în pgAdmin 4 -> Query Tool pe baza `db_campus_sports`, DUPĂ
-- 2026-12-10_payments.sql. Poate fi rulată de mai multe ori fără erori.
-- =====================================================================

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM information_schema.columns
                   WHERE table_name = 'bookings' AND column_name = 'price_tier') THEN
        ALTER TABLE bookings
            ADD COLUMN price_tier price_tier,
            ADD COLUMN price      numeric(8, 2);
        UPDATE bookings b SET price_tier =
            CASE WHEN u.role = 'student' THEN 'reduced' ELSE 'full' END::price_tier
        FROM users u WHERE u.id = b.user_id;
    END IF;
END
$$;

ALTER TABLE payments ADD COLUMN IF NOT EXISTS idempotency_key varchar(100);
CREATE INDEX IF NOT EXISTS ix_payments_expiring ON payments (expires_at)
    WHERE status IN ('pending', 'failed');
