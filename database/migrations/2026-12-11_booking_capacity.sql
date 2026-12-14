-- =====================================================================
-- Migrare KAN-14: regula anti-suprapunere pentru rezervări, în baza de date.
--   * funcția check_booking_capacity(): la o facilitate pot exista în același
--     timp cel mult `capacity` rezervări active (1 la teren, 4 la bazin etc.);
--   * triggerul trg_bookings_capacity, la INSERT și la schimbarea facilității,
--     intervalului sau stării unei rezervări active.
-- O încălcare dă eroarea 23P01 (exclusion_violation), constrângerea
-- `bookings_capacity`; aplicația o transformă în 409 SLOT_ALREADY_BOOKED.
-- Rezervările existente nu sunt reverificate (regula se aplică scrierilor noi).
-- Rulează în pgAdmin 4 -> Query Tool pe baza `db_campus_sports`.
-- Poate fi rulată de mai multe ori fără erori.
-- =====================================================================

CREATE OR REPLACE FUNCTION check_booking_capacity() RETURNS trigger AS $$
DECLARE
    v_capacity integer;
    v_taken    integer;
BEGIN
    -- Blocăm rândul facilității: două tranzacții care rezervă la aceeași facilitate
    -- se verifică pe rând (aceeași ordine ca în aplicație, deci fără blocaj reciproc).
    SELECT capacity INTO v_capacity FROM facilities WHERE id = NEW.facility_id FOR UPDATE;
    IF v_capacity IS NULL THEN
        RETURN NEW;  -- facilitate inexistentă: o refuză cheia străină
    END IF;

    SELECT count(*) INTO v_taken
      FROM bookings b
     WHERE b.facility_id = NEW.facility_id
       AND b.status = 'confirmed'
       AND b.id <> NEW.id
       AND b.start_time < NEW.end_time
       AND b.end_time > NEW.start_time;

    IF v_taken >= v_capacity THEN
        RAISE EXCEPTION 'Intervalul %–% este deja rezervat la facilitatea % (capacitate %).',
                NEW.start_time, NEW.end_time, NEW.facility_id, v_capacity
            USING ERRCODE = 'exclusion_violation', CONSTRAINT = 'bookings_capacity';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_bookings_capacity ON bookings;
CREATE TRIGGER trg_bookings_capacity
    BEFORE INSERT OR UPDATE OF facility_id, start_time, end_time, status ON bookings
    FOR EACH ROW WHEN (NEW.status = 'confirmed')
    EXECUTE FUNCTION check_booking_capacity();

-- Opțional, pentru verificare: rezervările active existente care depășesc deja
-- capacitatea (create înainte de regulă). Rezultat gol = totul este în regulă.
-- SELECT b.id, b.facility_id, b.start_time, b.end_time
--   FROM bookings b JOIN facilities f ON f.id = b.facility_id
--  WHERE b.status = 'confirmed'
--    AND (SELECT count(*) FROM bookings o
--          WHERE o.facility_id = b.facility_id AND o.status = 'confirmed'
--            AND o.start_time < b.end_time AND o.end_time > b.start_time) > f.capacity;
