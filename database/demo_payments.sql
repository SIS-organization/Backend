-- =====================================================================
-- Date DEMONSTRATIVE pentru plăți (doar pentru dezvoltare / demo, NU producție).
-- Creează 4 rezervări pentru mâine, cu plățile lor, ca paginile de administrare
-- (Plăți, Rezervări, Rapoarte) să aibă ce afișa până există fluxul de plată al
-- utilizatorilor:
--   * Andrei – Teren 10:00, plătită la preț redus (15 lei);
--   * Daria – Sală fitness 11:00, plătită la preț întreg (25 lei);
--   * Elena – Sală de sport 12:00, plătită și rambursată (15 lei);
--   * Vlad (extern) – Bazin 13:00, în așteptarea plății (30 lei).
-- Plata în așteptare expiră după 15 minute (rezervarea lui Vlad se anulează
-- automat, ca în aplicație).
-- Rulează în pgAdmin 4 -> Query Tool pe baza `db_campus_sports`, DUPĂ seed.sql
-- și migrările de plăți (inclusiv 2026-12-10_user_payments.sql). Rulată de două ori, nu dublează nimic (codurile
-- chitanțelor și rezervările din același interval sunt verificate).
-- =====================================================================

DO $$
DECLARE
    tomorrow timestamp := date_trunc('day', now() AT TIME ZONE 'Europe/Bucharest') + interval '1 day';
    paid_at  timestamp := (now() AT TIME ZONE 'Europe/Bucharest') - interval '1 hour';
    row record;
    new_booking integer;
    new_payment integer;
BEGIN
    FOR row IN
        SELECT * FROM (VALUES
            ('andrei.munteanu@student.usv.ro', 'Teren',         10, 15.00, 'reduced', 'succeeded'),
            ('daria.stan@student.usv.ro',      'Sală fitness',  11, 25.00, 'full',    'succeeded'),
            ('elena.rusu@usm.ro',              'Sală de sport', 12, 15.00, 'reduced', 'refunded'),
            ('vlad.ciobanu@example.com',       'Bazin',         13, 30.00, 'full',    'pending')
        ) AS t(email, facility, hour, amount, tier, status)
    LOOP
        -- Sare peste o rezervare care există deja pentru aceeași persoană și oră.
        IF EXISTS (
            SELECT 1 FROM bookings b JOIN users u ON u.id = b.user_id
            WHERE u.email = row.email AND b.start_time = tomorrow + make_interval(hours => row.hour)
        ) THEN
            CONTINUE;
        END IF;

        INSERT INTO bookings (user_id, facility_id, start_time, end_time, status,
                              price_tier, price)
        SELECT u.id, f.id,
               tomorrow + make_interval(hours => row.hour),
               tomorrow + make_interval(hours => row.hour + 1),
               CASE WHEN row.status = 'refunded' THEN 'cancelled' ELSE 'confirmed' END::booking_status,
               row.tier::price_tier, row.amount
        FROM users u, facilities f
        WHERE u.email = row.email AND f.name = row.facility
        RETURNING id INTO new_booking;

        INSERT INTO payments (booking_id, user_id, amount, price_tier, status, card_brand,
                              card_last4, attempts, expires_at, paid_at, refunded_amount,
                              receipt_number)
        SELECT new_booking, b.user_id, row.amount, row.tier::price_tier,
               row.status::payment_status,
               CASE WHEN row.status = 'pending' THEN NULL ELSE 'visa' END,
               CASE WHEN row.status = 'pending' THEN NULL ELSE '4242' END,
               CASE WHEN row.status = 'pending' THEN 0 ELSE 1 END,
               CASE WHEN row.status = 'pending' THEN (now() AT TIME ZONE 'Europe/Bucharest') + interval '15 minutes' END,
               CASE WHEN row.status = 'pending' THEN NULL ELSE paid_at END,
               CASE WHEN row.status = 'refunded' THEN row.amount ELSE 0 END,
               CASE WHEN row.status = 'pending' THEN NULL
                    ELSE 'CH-' || to_char(paid_at, 'YYYY') || '-' || lpad(new_booking::text, 6, '0') END
        FROM bookings b WHERE b.id = new_booking
        RETURNING id INTO new_payment;

        IF row.status = 'refunded' THEN
            UPDATE bookings SET cancelled_by = 'administrator',
                                cancel_reason = 'Demonstrație: anulare cu rambursare.'
            WHERE id = new_booking;
            INSERT INTO refunds (payment_id, amount, initiated_by, reason, status, completed_at)
            VALUES (new_payment, row.amount, 'administrator',
                    'Demonstrație: anulare cu rambursare.', 'succeeded',
                    now() AT TIME ZONE 'Europe/Bucharest');
        END IF;
    END LOOP;
END
$$;
