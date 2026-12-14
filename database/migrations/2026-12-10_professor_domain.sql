-- =====================================================================
-- Migrare: cadrele didactice folosesc domeniul `@usm.ro` (nu `@usv.ro`).
--   * conturile cu rolul `professor` și e-mail `...@usv.ro` primesc același
--     nume de utilizator pe `@usm.ro` (ex. elena.rusu@usv.ro → elena.rusu@usm.ro),
--     ca la următoarea autentificare SSO să fie găsit contul existent (cu
--     rezervările lui), nu să se creeze unul nou;
--   * un cont nu se modifică dacă adresa nouă există deja (e-mailul e unic).
-- Studenții (`@student.usv.ro`) și administratorii nu sunt atinși.
-- Rulează în pgAdmin 4 -> Query Tool pe baza `db_campus_sports`.
-- Poate fi rulată de mai multe ori fără erori.
-- =====================================================================

UPDATE users AS u
SET email = left(u.email, length(u.email) - length('@usv.ro')) || '@usm.ro'
WHERE u.role = 'professor'
  AND lower(u.email) LIKE '%@usv.ro'
  AND NOT EXISTS (
      SELECT 1 FROM users AS other
      WHERE lower(other.email) =
            lower(left(u.email, length(u.email) - length('@usv.ro')) || '@usm.ro')
  );
