-- =====================================================================
-- Migrare: prețurile facilităților (lei / interval de 60 de minute).
--   Teren          250.00 întreg / 125.00 redus
--   Bazin           60.00 întreg /  30.00 redus
--   Sală de sport  250.00 întreg / 125.00 redus
--   Sală fitness   250.00 întreg / 125.00 redus
-- Facilitățile se găsesc după nume, fără să conteze literele mari/mici
-- (UPPER). Numele se scriu cu diacritice, ca în seed.sql: „SALĂ”, nu „SALA”.
-- Se aplică doar rezervărilor noi: cele existente își păstrează prețul
-- fixat la creare.
-- Rulează în pgAdmin 4 -> Query Tool pe baza `db_campus_sports`, DUPĂ
-- 2026-12-10_payments.sql (care adaugă coloanele de preț).
-- Poate fi rulată de mai multe ori fără erori (dă același rezultat).
-- =====================================================================

-- Un singur UPDATE pentru toate facilitățile: lista de prețuri (VALUES)
-- se potrivește cu tabelul după numele scris cu majuscule.
UPDATE facilities AS f
SET full_price    = v.full_price,
    reduced_price = v.reduced_price
FROM (VALUES
    ('TEREN',         250.00, 125.00),
    ('BAZIN',          60.00,  30.00),
    ('SALĂ DE SPORT', 250.00, 125.00),
    ('SALĂ FITNESS',  250.00, 125.00)
) AS v(name, full_price, reduced_price)
WHERE UPPER(f.name) = v.name;

-- Verificare: cele 4 facilități trebuie să aibă prețurile de mai sus.
SELECT id, name, full_price, reduced_price FROM facilities ORDER BY id;
