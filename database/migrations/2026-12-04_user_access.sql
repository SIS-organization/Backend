-- =====================================================================
-- Migrare KAN-81: starea accesului unui cont și ultima autentificare.
--   * access_status: active (implicit) / suspended (blocat de un administrator)
--     / unverified (cont extern cu e-mailul încă neconfirmat);
--   * last_login_at: momentul ultimei autentificări reușite.
-- Conturile existente rămân active. Rulează în pgAdmin 4 -> Query Tool pe baza
-- `db_campus_sports`. Poate fi rulată de mai multe ori fără erori.
-- =====================================================================

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_type WHERE typname = 'access_status') THEN
        CREATE TYPE access_status AS ENUM ('active', 'suspended', 'unverified');
    END IF;
END $$;

ALTER TABLE users ADD COLUMN IF NOT EXISTS access_status access_status NOT NULL DEFAULT 'active';
ALTER TABLE users ADD COLUMN IF NOT EXISTS last_login_at timestamp;
