-- =====================================================================
-- USV Sport – structura bazei de date (PostgreSQL)
-- Rulează în pgAdmin 4: click dreapta pe baza `db_campus_sports` -> Query Tool,
-- lipește tot scriptul și apasă F5.
--
-- ATENȚIE: șterge și recreează tabelele de mai jos. Datele din ele se pierd.
-- Toate orele se păstrează ca timp local (Europe/Bucharest), fără fus orar.
-- =====================================================================

DROP TABLE IF EXISTS push_devices, auth_sessions, monthly_report_emails, facility_reports, facility_ratings, refunds, payments, notification_preferences, admin_preferences, audit_log, notification_deliveries, notifications, waitlist_entries, waitlist_notifications,
                     blocked_slots, incidents, university_activities,
                     bookings, facilities, users CASCADE;
DROP TYPE IF EXISTS user_role, facility_type, booking_status, block_reason, cancellation_source,
                    waitlist_status, notification_category,
                    activity_type, activity_status, recurrence_frequency,
                    incident_type, incident_status, audit_event_type, access_status,
                    delivery_status, payment_status, price_tier, refund_status, report_status CASCADE;
DROP FUNCTION IF EXISTS set_updated_at() CASCADE;
DROP FUNCTION IF EXISTS prevent_audit_log_change() CASCADE;
DROP FUNCTION IF EXISTS check_booking_capacity() CASCADE;

-- ---------- Tipuri enumerate ----------
CREATE TYPE user_role      AS ENUM ('student', 'professor', 'external', 'administrator');
-- Starea accesului unui cont (KAN-81): `unverified` = cont extern cu e-mailul
-- neconfirmat; `suspended` = blocat de un administrator.
CREATE TYPE access_status  AS ENUM ('active', 'suspended', 'unverified');
CREATE TYPE facility_type  AS ENUM ('football_field', 'gym', 'swimming_pool', 'sports_hall');
CREATE TYPE booking_status AS ENUM ('confirmed', 'cancelled', 'completed');
CREATE TYPE block_reason   AS ENUM ('university_course', 'university_event', 'maintenance',
                                    'repair', 'cleaning', 'other');
-- Cine a anulat o rezervare (valorile din Swagger, fără plăți).
CREATE TYPE cancellation_source AS ENUM ('user', 'administrator', 'maintenance',
                                         'university_activity', 'system');
-- Starea unei intrări pe lista de așteptare (valorile din Swagger).
CREATE TYPE waitlist_status AS ENUM ('active', 'offered', 'fulfilled', 'declined',
                                     'expired', 'cancelled');
CREATE TYPE notification_category AS ENUM ('booking_confirmation', 'reminder', 'cancellation',
                                           'waitlist_offer', 'university_activity', 'maintenance',
                                           'incident_urgent', 'reopening', 'payment_receipt',
                                           'payment_refund', 'payment_expired',
                                           'report_update',    -- KAN-109: sesizări
                                           -- doar pentru administratori (clopoțelul; migrarea 0005)
                                           'facility_report_new', 'delivery_failed');
-- Activitățile universității (KAN-13; valorile din Swagger: ActivityType, Recurrence, status).
CREATE TYPE activity_type        AS ENUM ('course', 'event');
CREATE TYPE activity_status      AS ENUM ('published', 'cancelled');
CREATE TYPE recurrence_frequency AS ENUM ('none', 'weekly');
-- Incidentele / închiderile de mentenanță (Swagger: IncidentType, IncidentStatus).
CREATE TYPE incident_type   AS ENUM ('urgent_cleaning', 'scheduled_cleaning', 'repair',
                                     'equipment_failure', 'maintenance');
CREATE TYPE incident_status AS ENUM ('active', 'reopened_early', 'closed');
-- Starea livrării unei alerte pe SMS / e-mail / push (KAN-84; Swagger: DeliveryStatus).
CREATE TYPE delivery_status AS ENUM ('queued', 'sent', 'delivered', 'retrying', 'failed');
-- Tipurile de evenimente din jurnalul de acțiuni (Swagger: AuditEventType).
CREATE TYPE audit_event_type AS ENUM ('maintenance_closure', 'booking_cancelled', 'quota_refunded',
                                      'notification_sent', 'notification_failed',
                                      'notification_retried', 'reservation_confirmed',
                                      'activity_created', 'activity_updated', 'activity_cancelled',
                                      'facility_reopened', 'user_access_changed',
                                      'user_profile_viewed', 'facility_created',
                                      'facility_updated', 'facility_deactivated',
                                      'preferences_updated', 'payment_succeeded',
                                      'payment_failed', 'payment_refunded',
                                      'booking_released_early',
                                      'report_status_changed');   -- KAN-109
-- Plățile (Swagger: PaymentStatus, PriceTier): tariful unei rezervări și starea plății.
CREATE TYPE price_tier     AS ENUM ('reduced', 'full');
CREATE TYPE payment_status AS ENUM ('pending', 'succeeded', 'failed', 'expired', 'cancelled', 'refunded');
CREATE TYPE refund_status  AS ENUM ('pending', 'succeeded', 'failed');
-- Starea unei sesizări (KAN-107): nouă → în lucru → rezolvată.
CREATE TYPE report_status  AS ENUM ('new', 'in_progress', 'resolved');

-- ---------- Actualizare automată a coloanei updated_at ----------
CREATE FUNCTION set_updated_at() RETURNS trigger AS $$
BEGIN
    NEW.updated_at = now() AT TIME ZONE 'Europe/Bucharest';
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

-- ---------- users ----------
CREATE TABLE users (
    id            integer GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
    email         varchar(100) NOT NULL UNIQUE,
    first_name    varchar(50)  NOT NULL,
    last_name     varchar(50)  NOT NULL,
    password_hash varchar(255) NOT NULL,
    role          user_role    NOT NULL,
    access_status access_status NOT NULL DEFAULT 'active',  -- KAN-81
    last_login_at timestamp,                                 -- ultima autentificare
    created_at    timestamp    NOT NULL DEFAULT (now() AT TIME ZONE 'Europe/Bucharest'),
    updated_at    timestamp    NOT NULL DEFAULT (now() AT TIME ZONE 'Europe/Bucharest')
);

-- ---------- facilities ----------
-- KAN-82: descrierea, imaginea, sporturile, dotările și programul se păstrează
-- pe fiecare facilitate (le editează administratorul). `is_active = false` =
-- facilitate dezactivată: nu se mai rezervă, dar rândul și istoricul rămân.
CREATE TABLE facilities (
    id           integer GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
    name         varchar(100)  NOT NULL,
    type         facility_type NOT NULL,
    capacity     integer       NOT NULL DEFAULT 1,   -- rezervări simultane (ex. 4 culoare la bazin)
    location     varchar(150)  NOT NULL,
    description  varchar(500),
    image_url    varchar(500),
    sports       text[]        NOT NULL,             -- coduri SportCode (cel puțin unul)
    amenities    text[]        NOT NULL DEFAULT '{}', -- coduri AmenityCode
    opening_time time          NOT NULL DEFAULT '08:00',
    closing_time time          NOT NULL DEFAULT '21:00',
    -- Prețurile unui interval de 60 de minute, în lei: întreg și redus (primele 4
    -- rezervări ale lunii pentru studenți și cadre didactice).
    full_price    numeric(8, 2) NOT NULL DEFAULT 0,
    reduced_price numeric(8, 2) NOT NULL DEFAULT 0,
    is_active    boolean       NOT NULL DEFAULT true,
    created_at   timestamp     NOT NULL DEFAULT (now() AT TIME ZONE 'Europe/Bucharest'),
    updated_at   timestamp     NOT NULL DEFAULT (now() AT TIME ZONE 'Europe/Bucharest'),
    CONSTRAINT ck_facilities_capacity CHECK (capacity >= 1),
    CONSTRAINT ck_facilities_sports CHECK (
        cardinality(sports) >= 1
        AND sports <@ ARRAY['football', 'fitness', 'swimming', 'basketball', 'volleyball',
                            'tennis']::text[]),
    CONSTRAINT ck_facilities_amenities CHECK (
        amenities <@ ARRAY['changing_rooms', 'showers', 'floodlights', 'accessibility', 'cardio',
                           'weights', 'swim_lanes', 'bleachers', 'sports_flooring']::text[]),
    CONSTRAINT ck_facilities_hours CHECK (closing_time > opening_time),
    CONSTRAINT ck_facilities_prices CHECK (
        reduced_price >= 0 AND full_price >= reduced_price AND full_price <= 10000)
);

-- ---------- bookings ----------
CREATE TABLE bookings (
    id                integer GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
    user_id           integer        NOT NULL REFERENCES users (id),
    facility_id       integer        NOT NULL REFERENCES facilities (id),
    start_time        timestamp      NOT NULL,
    end_time          timestamp      NOT NULL,
    status            booking_status NOT NULL DEFAULT 'confirmed',
    early_released_at timestamp,
    cancelled_by      cancellation_source,   -- completat doar la anulare
    cancel_reason     varchar(300),          -- motivul anulării (opțional)
    replaced_booking_id integer REFERENCES bookings (id),  -- rezervarea înlocuită la o mutare
    -- Tariful și prețul fixate la creare (NULL pentru rezervările de dinainte de plăți).
    -- `reduced` = una dintre cele 4 rezervări ale lunii la preț redus.
    price_tier        price_tier,
    price             numeric(8, 2),
    -- Momentul trimiterii reminderului (KAN-49); NULL = încă netrimis.
    reminder_sent_at  timestamp,
    created_at       timestamp      NOT NULL DEFAULT (now() AT TIME ZONE 'Europe/Bucharest'),
    updated_at        timestamp      NOT NULL DEFAULT (now() AT TIME ZONE 'Europe/Bucharest'),
    CONSTRAINT ck_bookings_interval CHECK (end_time > start_time)
);
CREATE INDEX ix_bookings_facility_start ON bookings (facility_id, start_time);
CREATE INDEX ix_bookings_user_start     ON bookings (user_id, start_time);
-- Rezervările active care încă așteaptă reminderul (căutate de procesul din fundal).
CREATE INDEX ix_bookings_reminder_due  ON bookings (start_time)
    WHERE status = 'confirmed' AND reminder_sent_at IS NULL;

-- ---------- university_activities ----------
-- Cursurile și evenimentele USV (KAN-13, folosite de KAN-55). Activitatea este „definiția”;
-- fiecare apariție (o singură dată sau săptămânal până la `recurrence_until`) este un rând
-- în `blocked_slots` cu `activity_id`, deci calendarul public o vede ca interval blocat.
-- Codul afișat („ACT-122”) se calculează din `id`.
CREATE TABLE university_activities (
    id                 integer GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
    name               varchar(150)         NOT NULL,
    type               activity_type        NOT NULL,
    facility_id        integer              NOT NULL REFERENCES facilities (id),
    organizer          varchar(150)         NOT NULL,
    start_time         timestamp            NOT NULL,   -- prima apariție
    end_time           timestamp            NOT NULL,
    recurrence         recurrence_frequency NOT NULL DEFAULT 'none',
    recurrence_until   date,                            -- ultima zi (doar pentru `weekly`)
    calendar_message   varchar(200),                    -- mesajul afișat în calendar
    status             activity_status      NOT NULL DEFAULT 'published',
    created_by_user_id integer              NOT NULL REFERENCES users (id),
    cancelled_at       timestamp,
    created_at         timestamp            NOT NULL DEFAULT (now() AT TIME ZONE 'Europe/Bucharest'),
    updated_at         timestamp            NOT NULL DEFAULT (now() AT TIME ZONE 'Europe/Bucharest'),
    CONSTRAINT ck_activities_interval CHECK (end_time > start_time),
    CONSTRAINT ck_activities_name CHECK (char_length(btrim(name)) >= 3),
    CONSTRAINT ck_activities_organizer CHECK (char_length(btrim(organizer)) >= 1),
    -- `weekly` cere data ultimei apariții (cel puțin ziua primei apariții); `none` nu o are.
    CONSTRAINT ck_activities_recurrence CHECK (
        (recurrence = 'none' AND recurrence_until IS NULL)
        OR (recurrence = 'weekly' AND recurrence_until IS NOT NULL
            AND recurrence_until >= start_time::date)
    ),
    -- O activitate anulată are momentul anulării, iar una publicată nu îl are.
    CONSTRAINT ck_activities_cancelled CHECK ((status = 'cancelled') = (cancelled_at IS NOT NULL))
);
CREATE INDEX ix_activities_facility_start ON university_activities (facility_id, start_time);

-- ---------- incidents ----------
-- Închiderile de mentenanță (KAN-13, folosite de KAN-56, KAN-57, KAN-58). Blocarea efectivă
-- este un rând în `blocked_slots` cu `incident_id`. Codul afișat („INC-204”) vine din `id`.
-- Contoarele (rezervări afectate, cote restituite, persoane notificate) se salvează la
-- confirmare, ca rezumatul să rămână același și după ce rezervările se schimbă.
CREATE TABLE incidents (
    id                  integer GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
    facility_id         integer         NOT NULL REFERENCES facilities (id),
    type                incident_type   NOT NULL,
    status              incident_status NOT NULL DEFAULT 'active',
    public_reason       varchar(300)    NOT NULL,       -- vizibil pentru utilizatori
    internal_note       varchar(500),                   -- doar pentru administratori
    start_time          timestamp       NOT NULL,
    end_time            timestamp       NOT NULL,
    -- Canalele alese la blocare (Swagger: Channel).
    notify_channels     varchar(10)[]   NOT NULL DEFAULT ARRAY['sms', 'push', 'email']::varchar(10)[],
    affected_bookings   integer         NOT NULL DEFAULT 0,
    quotas_refunded     integer         NOT NULL DEFAULT 0,
    notified_users      integer         NOT NULL DEFAULT 0,
    created_by_user_id  integer         NOT NULL REFERENCES users (id),
    -- Deblocarea anticipată (KAN-58): când s-a făcut, de cine și de la ce oră e liber din nou.
    reopened_at         timestamp,
    reopened_from       timestamp,
    reopened_by_user_id integer         REFERENCES users (id),
    created_at          timestamp       NOT NULL DEFAULT (now() AT TIME ZONE 'Europe/Bucharest'),
    updated_at          timestamp       NOT NULL DEFAULT (now() AT TIME ZONE 'Europe/Bucharest'),
    CONSTRAINT ck_incidents_interval CHECK (end_time > start_time),
    CONSTRAINT ck_incidents_public_reason CHECK (char_length(btrim(public_reason)) >= 5),
    CONSTRAINT ck_incidents_channels CHECK (
        notify_channels <@ ARRAY['push', 'email', 'sms', 'in_app']::varchar(10)[]
    ),
    CONSTRAINT ck_incidents_counters CHECK (
        affected_bookings >= 0 AND quotas_refunded >= 0 AND notified_users >= 0
        AND quotas_refunded <= affected_bookings
    ),
    -- `reopened_early` ⇔ toate cele trei câmpuri de deblocare sunt completate,
    -- iar ora redeschiderii este în interiorul perioadei blocate.
    CONSTRAINT ck_incidents_reopen CHECK (
        (status = 'reopened_early') = (reopened_at IS NOT NULL)
        AND (reopened_at IS NULL) = (reopened_from IS NULL)
        AND (reopened_at IS NULL) = (reopened_by_user_id IS NULL)
        AND (reopened_from IS NULL OR (reopened_from >= start_time AND reopened_from < end_time))
    )
);
CREATE INDEX ix_incidents_facility_start ON incidents (facility_id, start_time);
CREATE INDEX ix_incidents_status ON incidents (status);

-- ---------- blocked_slots ----------
-- Un interval blocat. `activity_id` / `incident_id` arată de unde vine blocarea
-- (cel mult unul dintre ele; ambele NULL = blocare veche, creată direct).
CREATE TABLE blocked_slots (
    id                 integer GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
    facility_id        integer      NOT NULL REFERENCES facilities (id),
    created_by_user_id integer      NOT NULL REFERENCES users (id),
    start_time         timestamp    NOT NULL,
    end_time           timestamp    NOT NULL,
    reason             block_reason NOT NULL,
    description        text,
    activity_id        integer      REFERENCES university_activities (id),
    incident_id        integer      REFERENCES incidents (id),
    created_at         timestamp    NOT NULL DEFAULT (now() AT TIME ZONE 'Europe/Bucharest'),
    updated_at         timestamp    NOT NULL DEFAULT (now() AT TIME ZONE 'Europe/Bucharest'),
    CONSTRAINT ck_blocked_slots_interval CHECK (end_time > start_time),
    CONSTRAINT ck_blocked_slots_single_source CHECK (activity_id IS NULL OR incident_id IS NULL)
);
CREATE INDEX ix_blocked_slots_facility_start ON blocked_slots (facility_id, start_time);
CREATE INDEX ix_blocked_slots_activity ON blocked_slots (activity_id) WHERE activity_id IS NOT NULL;
CREATE INDEX ix_blocked_slots_incident ON blocked_slots (incident_id) WHERE incident_id IS NOT NULL;

-- ---------- waitlist_entries ----------
-- Lista de așteptare pentru un interval ocupat. Ordinea în listă = ordinea `id`.
-- `replace_booking_id`: la acceptarea ofertei, această rezervare este înlocuită (mutare).
CREATE TABLE waitlist_entries (
    id                 integer GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
    user_id            integer         NOT NULL REFERENCES users (id),
    facility_id        integer         NOT NULL REFERENCES facilities (id),
    start_time         timestamp       NOT NULL,
    end_time           timestamp       NOT NULL,
    status             waitlist_status NOT NULL DEFAULT 'active',
    replace_booking_id integer         REFERENCES bookings (id),
    offered_at         timestamp,
    offer_expires_at   timestamp,
    created_at         timestamp       NOT NULL DEFAULT (now() AT TIME ZONE 'Europe/Bucharest'),
    updated_at         timestamp       NOT NULL DEFAULT (now() AT TIME ZONE 'Europe/Bucharest'),
    CONSTRAINT ck_waitlist_interval CHECK (end_time > start_time)
);
CREATE INDEX ix_waitlist_facility_start ON waitlist_entries (facility_id, start_time);
-- Un utilizator apare o singură dată (activ) pe același interval.
CREATE UNIQUE INDEX uq_waitlist_open_entry ON waitlist_entries (user_id, facility_id, start_time)
    WHERE status IN ('active', 'offered');

-- ---------- notifications ----------
-- Notificările din aplicație (centrul de notificări; Epic 8 adaugă e-mail și preferințe).
CREATE TABLE notifications (
    id                integer GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
    user_id           integer               NOT NULL REFERENCES users (id),
    category          notification_category NOT NULL,
    title             varchar(150)          NOT NULL,
    body              text                  NOT NULL,
    booking_id        integer               REFERENCES bookings (id),
    waitlist_entry_id integer               REFERENCES waitlist_entries (id),
    incident_id       integer               REFERENCES incidents (id),   -- Swagger: related.incidentId
    read_at           timestamp,
    created_at        timestamp             NOT NULL DEFAULT (now() AT TIME ZONE 'Europe/Bucharest'),
    updated_at        timestamp             NOT NULL DEFAULT (now() AT TIME ZONE 'Europe/Bucharest')
);
CREATE INDEX ix_notifications_user_created ON notifications (user_id, created_at DESC);
-- Notificările necitite ale unui utilizator (insigna din meniu, KAN-50).
CREATE INDEX ix_notifications_user_unread  ON notifications (user_id) WHERE read_at IS NULL;

-- ---------- notification_deliveries ----------
-- Livrarea notificărilor pe canalele externe (KAN-84): un rând per notificare și canal,
-- cu încercările, ultima eroare și ora următoarei reîncercări automate.
CREATE TABLE notification_deliveries (
    id              integer         GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
    notification_id integer         NOT NULL REFERENCES notifications (id) ON DELETE CASCADE,
    channel         varchar(10)     NOT NULL,
    status          delivery_status NOT NULL DEFAULT 'queued',
    reference       varchar(50),    -- codul afișat (ex. „USV-1021-042”, „INC-204”)
    attempts        integer         NOT NULL DEFAULT 0,
    last_error      varchar(300),
    next_attempt_at timestamp,      -- NULL = nu mai urmează o încercare automată
    sent_at         timestamp,
    created_at      timestamp       NOT NULL DEFAULT (now() AT TIME ZONE 'Europe/Bucharest'),
    updated_at      timestamp       NOT NULL DEFAULT (now() AT TIME ZONE 'Europe/Bucharest'),
    CONSTRAINT ck_deliveries_channel  CHECK (channel IN ('sms', 'email', 'push')),
    CONSTRAINT ck_deliveries_attempts CHECK (attempts >= 0),
    CONSTRAINT uq_deliveries_notification_channel UNIQUE (notification_id, channel)
);
-- Coada de reîncercare: doar livrările care mai așteaptă o încercare.
CREATE INDEX ix_deliveries_due     ON notification_deliveries (next_attempt_at)
    WHERE status IN ('queued', 'retrying');
CREATE INDEX ix_deliveries_created ON notification_deliveries (created_at DESC);

-- ---------- payments ----------
-- Plata unei rezervări (una per rezervare). Sumele sunt în lei, cu 2 zecimale.
-- Datele cardului nu se păstrează: doar marca și ultimele 4 cifre.
CREATE TABLE payments (
    id              integer        GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
    booking_id      integer        NOT NULL UNIQUE REFERENCES bookings (id),
    user_id         integer        NOT NULL REFERENCES users (id),
    amount          numeric(8, 2)  NOT NULL,
    currency        char(3)        NOT NULL DEFAULT 'RON',
    price_tier      price_tier     NOT NULL,
    status          payment_status NOT NULL DEFAULT 'pending',
    method          varchar(10)    NOT NULL DEFAULT 'card',
    card_brand      varchar(20),
    card_last4      char(4),
    failure_code    varchar(50),
    failure_message varchar(200),
    attempts        integer        NOT NULL DEFAULT 0,
    expires_at      timestamp,      -- până când se poate plăti (`pending`)
    paid_at         timestamp,
    refunded_amount numeric(8, 2)  NOT NULL DEFAULT 0,
    receipt_number  varchar(20)    UNIQUE,   -- ex. „CH-2026-000184”, la plată
    idempotency_key varchar(100),   -- antetul `Idempotency-Key` al plății reușite
    created_at      timestamp      NOT NULL DEFAULT (now() AT TIME ZONE 'Europe/Bucharest'),
    updated_at      timestamp      NOT NULL DEFAULT (now() AT TIME ZONE 'Europe/Bucharest'),
    CONSTRAINT ck_payments_amount   CHECK (amount > 0),
    CONSTRAINT ck_payments_refunded CHECK (refunded_amount >= 0 AND refunded_amount <= amount),
    CONSTRAINT ck_payments_currency CHECK (currency = 'RON'),
    CONSTRAINT ck_payments_last4    CHECK (card_last4 IS NULL OR card_last4 ~ '^[0-9]{4}$'),
    CONSTRAINT ck_payments_paid     CHECK (status NOT IN ('succeeded', 'refunded') OR paid_at IS NOT NULL)
);
CREATE INDEX ix_payments_created ON payments (created_at DESC);
CREATE INDEX ix_payments_paid    ON payments (paid_at) WHERE paid_at IS NOT NULL;
CREATE INDEX ix_payments_user    ON payments (user_id, created_at DESC);
-- Plățile neîncasate care expiră (anularea automată după 15 minute).
CREATE INDEX ix_payments_expiring ON payments (expires_at) WHERE status IN ('pending', 'failed');

-- ---------- refunds ----------
-- Rambursările (mereu integrale): cine le-a cerut, de ce și când s-au încheiat.
CREATE TABLE refunds (
    id            integer             GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
    payment_id    integer             NOT NULL REFERENCES payments (id),
    amount        numeric(8, 2)       NOT NULL,
    initiated_by  cancellation_source NOT NULL,   -- user / administrator / maintenance / ...
    actor_user_id integer             REFERENCES users (id),
    reason        varchar(300),
    status        refund_status       NOT NULL DEFAULT 'pending',
    created_at    timestamp           NOT NULL DEFAULT (now() AT TIME ZONE 'Europe/Bucharest'),
    completed_at  timestamp,
    CONSTRAINT ck_refunds_amount CHECK (amount > 0)
);
CREATE INDEX ix_refunds_payment   ON refunds (payment_id);
CREATE INDEX ix_refunds_completed ON refunds (completed_at) WHERE completed_at IS NOT NULL;

-- ---------- audit_log ----------
-- Jurnalul de acțiuni (KAN-13, folosit de KAN-59): cine, ce și când. Se poate doar ADĂUGA:
-- un trigger refuză UPDATE și DELETE, ca intervențiile să rămână trasabile.
-- `actor_user_id` NULL = acțiune a sistemului (ex. reîncercarea unei notificări).
CREATE TABLE audit_log (
    id             bigint GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
    occurred_at    timestamp        NOT NULL DEFAULT (now() AT TIME ZONE 'Europe/Bucharest'),
    type           audit_event_type NOT NULL,
    title          varchar(150)     NOT NULL,
    description    varchar(500),
    result         varchar(150),
    reference      varchar(50),     -- codul afișat (ex. „INC-204”, „USV-1021-042”)
    actor_user_id  integer          REFERENCES users (id),
    target_user_id integer          REFERENCES users (id),   -- contul vizat (acces, profil)
    facility_id    integer          REFERENCES facilities (id),
    incident_id    integer          REFERENCES incidents (id),
    activity_id    integer          REFERENCES university_activities (id),
    CONSTRAINT ck_audit_log_title CHECK (char_length(btrim(title)) >= 1)
);
CREATE INDEX ix_audit_log_occurred   ON audit_log (occurred_at DESC);
CREATE INDEX ix_audit_log_actor      ON audit_log (actor_user_id, occurred_at DESC);
CREATE INDEX ix_audit_log_target     ON audit_log (target_user_id, occurred_at DESC) WHERE target_user_id IS NOT NULL;
CREATE INDEX ix_audit_log_facility   ON audit_log (facility_id, occurred_at DESC) WHERE facility_id IS NOT NULL;
CREATE INDEX ix_audit_log_incident   ON audit_log (incident_id) WHERE incident_id IS NOT NULL;

-- ---------- Regula anti-suprapunere pentru rezervări (KAN-14) ----------
-- La o facilitate pot exista în același timp cel mult `capacity` rezervări active
-- (ex. 1 la teren, 4 culoare la bazin). Aplicația verifică deja regula înainte de
-- salvare; baza de date o garantează și ea, pentru orice scriere (cereri simultane,
-- scripturi, pgAdmin). O încălcare dă eroarea `exclusion_violation` (23P01) cu
-- constrângerea `bookings_capacity`, pe care aplicația o transformă în 409.
CREATE FUNCTION check_booking_capacity() RETURNS trigger AS $$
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

-- Jurnalul nu poate fi modificat sau șters rând cu rând.
CREATE FUNCTION prevent_audit_log_change() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'Jurnalul de acțiuni nu poate fi modificat sau șters.'
        USING ERRCODE = 'insufficient_privilege';
END;
$$ LANGUAGE plpgsql;

-- ---------- admin_preferences ----------
-- Preferințele contului de administrator (KAN-83; Swagger: AdminPreferences).
-- Un rând per administrator, creat la prima salvare; fără rând = valorile implicite.
-- Doar notificările în aplicație (opțiunile pe e-mail au fost scoase în migrarea 0005).
CREATE TABLE admin_preferences (
    user_id              integer   PRIMARY KEY REFERENCES users (id) ON DELETE CASCADE,
    in_app_notifications boolean   NOT NULL DEFAULT true,
    created_at           timestamp NOT NULL DEFAULT (now() AT TIME ZONE 'Europe/Bucharest'),
    updated_at           timestamp NOT NULL DEFAULT (now() AT TIME ZONE 'Europe/Bucharest')
);

-- ---------- notification_preferences ----------
-- Canalele alese de utilizator pentru notificări (KAN-52; Swagger: NotificationPreferences).
-- Un rând per utilizator, creat la prima salvare; fără rând = e-mail pornit peste tot.
-- În aplicație nu se poate opri; incidentele urgente pleacă mereu și pe e-mail.
CREATE TABLE notification_preferences (
    user_id                integer        PRIMARY KEY REFERENCES users (id) ON DELETE CASCADE,
    email_enabled          boolean        NOT NULL DEFAULT true,
    email_muted_categories varchar(40)[]  NOT NULL DEFAULT '{}',   -- categoriile fără e-mail
    created_at             timestamp      NOT NULL DEFAULT (now() AT TIME ZONE 'Europe/Bucharest'),
    updated_at             timestamp      NOT NULL DEFAULT (now() AT TIME ZONE 'Europe/Bucharest')
);

-- ---------- facility_ratings ----------
-- Evaluarea unei facilități după o rezervare încheiată (KAN-107; folosită de KAN-108).
-- Cel mult o evaluare per rezervare. Utilizatorul și facilitatea vin din rezervare
-- (nu se repetă aici, deci nu pot ajunge să nu se potrivească).
CREATE TABLE facility_ratings (
    id         integer      GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
    booking_id integer      NOT NULL REFERENCES bookings (id) ON DELETE CASCADE,
    score      smallint     NOT NULL,                -- nota, de la 1 la 5
    comment    varchar(500),                         -- opțional
    created_at timestamp    NOT NULL DEFAULT (now() AT TIME ZONE 'Europe/Bucharest'),
    updated_at timestamp    NOT NULL DEFAULT (now() AT TIME ZONE 'Europe/Bucharest'),
    CONSTRAINT uq_ratings_booking UNIQUE (booking_id),
    CONSTRAINT ck_ratings_score   CHECK (score BETWEEN 1 AND 5),
    CONSTRAINT ck_ratings_comment CHECK (comment IS NULL OR length(btrim(comment)) > 0)
);

-- ---------- facility_reports ----------
-- Sesizările utilizatorilor despre o facilitate (KAN-107; folosite de KAN-109), ex.
-- „plasă ruptă”. Starea: nouă → în lucru → rezolvată. Fotografia (opțională) stă în
-- tabel: JPEG, PNG sau WebP, cel mult 2 MB.
CREATE TABLE facility_reports (
    id                  integer       GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
    user_id             integer       NOT NULL REFERENCES users (id),
    facility_id         integer       NOT NULL REFERENCES facilities (id),
    booking_id          integer       REFERENCES bookings (id) ON DELETE SET NULL,  -- opțional
    description         varchar(1000) NOT NULL,
    status              report_status NOT NULL DEFAULT 'new',
    photo               bytea,
    photo_content_type  varchar(20),
    admin_note          varchar(500),                -- răspunsul administratorului
    resolved_by_user_id integer       REFERENCES users (id),
    resolved_at         timestamp,
    created_at          timestamp     NOT NULL DEFAULT (now() AT TIME ZONE 'Europe/Bucharest'),
    updated_at          timestamp     NOT NULL DEFAULT (now() AT TIME ZONE 'Europe/Bucharest'),
    CONSTRAINT ck_reports_description CHECK (length(btrim(description)) >= 10),
    CONSTRAINT ck_reports_photo       CHECK ((photo IS NULL) = (photo_content_type IS NULL)),
    CONSTRAINT ck_reports_photo_type  CHECK (photo_content_type IS NULL
                                             OR photo_content_type IN ('image/jpeg', 'image/png', 'image/webp')),
    CONSTRAINT ck_reports_photo_size  CHECK (photo IS NULL OR octet_length(photo) BETWEEN 1 AND 2097152),
    CONSTRAINT ck_reports_resolved    CHECK ((status = 'resolved') = (resolved_at IS NOT NULL))
);
-- Lista administratorului (după stare, cele mai noi primele) și „sesizările mele”.
CREATE INDEX ix_reports_status_created ON facility_reports (status, created_at DESC);
CREATE INDEX ix_reports_user           ON facility_reports (user_id, created_at DESC);
CREATE INDEX ix_reports_facility       ON facility_reports (facility_id);

-- ---------- monthly_report_emails ----------
-- Raportul lunar trimis pe e-mail administratorilor (KAN-113): un rând per lună și
-- per administrator, ca raportul să plece o singură dată, cu reîncercări la eroare.
CREATE TABLE monthly_report_emails (
    id              integer         GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
    period_start    date            NOT NULL,   -- prima zi a lunii raportate
    admin_user_id   integer         NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    status          delivery_status NOT NULL DEFAULT 'queued',
    attempts        integer         NOT NULL DEFAULT 0,
    last_error      varchar(300),
    next_attempt_at timestamp,      -- NULL = se trimite la prima rundă
    sent_at         timestamp,
    created_at      timestamp       NOT NULL DEFAULT (now() AT TIME ZONE 'Europe/Bucharest'),
    updated_at      timestamp       NOT NULL DEFAULT (now() AT TIME ZONE 'Europe/Bucharest'),
    CONSTRAINT uq_monthly_reports_period_admin UNIQUE (period_start, admin_user_id),
    CONSTRAINT ck_monthly_reports_period       CHECK (EXTRACT(DAY FROM period_start) = 1),
    CONSTRAINT ck_monthly_reports_attempts     CHECK (attempts >= 0),
    CONSTRAINT ck_monthly_reports_sent         CHECK ((status = 'sent') = (sent_at IS NOT NULL))
);
-- Ce mai este de trimis (ca în coada notificărilor).
CREATE INDEX ix_monthly_reports_due ON monthly_report_emails (next_attempt_at)
    WHERE status IN ('queued', 'retrying');

-- ---------- auth_sessions ----------
-- O sesiune = o autentificare SSO. Păstrează DOAR amprenta (SHA-256) token-ului de
-- reînnoire, niciodată token-ul. La fiecare /auth/refresh token-ul se schimbă (rotire);
-- amprenta celui vechi rămâne în `previous_token_hash`, ca refolosirea lui (semn că a
-- fost furat) să încheie sesiunea. /auth/logout o încheie (`revoked_at`), iar token-urile
-- de acces emise pentru ea nu mai sunt acceptate.
CREATE TABLE auth_sessions (
    id                  integer      GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
    user_id             integer      NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    refresh_token_hash  char(64)     NOT NULL,
    previous_token_hash char(64),
    expires_at          timestamp    NOT NULL,   -- reînnoirea nu mai este posibilă după
    last_used_at        timestamp    NOT NULL DEFAULT (now() AT TIME ZONE 'Europe/Bucharest'),
    revoked_at          timestamp,               -- NULL = sesiune activă
    revoked_reason      varchar(30),             -- logout, reuse, suspended, limit
    created_at          timestamp    NOT NULL DEFAULT (now() AT TIME ZONE 'Europe/Bucharest'),
    updated_at          timestamp    NOT NULL DEFAULT (now() AT TIME ZONE 'Europe/Bucharest'),
    CONSTRAINT uq_auth_sessions_refresh  UNIQUE (refresh_token_hash),
    CONSTRAINT ck_auth_sessions_revoked  CHECK ((revoked_at IS NULL) = (revoked_reason IS NULL)),
    CONSTRAINT ck_auth_sessions_hash     CHECK (refresh_token_hash ~ '^[0-9a-f]{64}$')
);
-- Refolosirea unui token vechi se caută după amprenta lui.
CREATE INDEX ix_auth_sessions_previous ON auth_sessions (previous_token_hash)
    WHERE previous_token_hash IS NOT NULL;
-- Sesiunile active ale unui utilizator (limita de sesiuni, suspendarea contului).
CREATE INDEX ix_auth_sessions_user_active ON auth_sessions (user_id)
    WHERE revoked_at IS NULL;

-- ---------- push_devices ----------
-- Dispozitivele (browser, Android, iOS) pe care utilizatorul primește notificări push.
-- `token` este identificatorul dat de serviciul de push (FCM / Web Push) și e necesar
-- la trimitere; unicitatea se verifică pe amprenta lui (un index pe un text lung de
-- până la 4096 de caractere ar depăși limita unui index B-tree). Același dispozitiv
-- înregistrat de alt cont trece la contul nou.
CREATE TABLE push_devices (
    id           integer       GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
    user_id      integer       NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    token        varchar(4096) NOT NULL,
    token_hash   char(64)      NOT NULL,
    platform     varchar(10)   NOT NULL,
    last_seen_at timestamp     NOT NULL DEFAULT (now() AT TIME ZONE 'Europe/Bucharest'),
    created_at   timestamp     NOT NULL DEFAULT (now() AT TIME ZONE 'Europe/Bucharest'),
    updated_at   timestamp     NOT NULL DEFAULT (now() AT TIME ZONE 'Europe/Bucharest'),
    CONSTRAINT uq_push_devices_token     UNIQUE (token_hash),
    CONSTRAINT ck_push_devices_platform  CHECK (platform IN ('web', 'android', 'ios')),
    CONSTRAINT ck_push_devices_token     CHECK (length(token) > 0),
    CONSTRAINT ck_push_devices_hash      CHECK (token_hash ~ '^[0-9a-f]{64}$')
);
CREATE INDEX ix_push_devices_user ON push_devices (user_id);


-- ---------- Triggere pentru updated_at ----------
CREATE TRIGGER trg_users_updated_at                  BEFORE UPDATE ON users                  FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE TRIGGER trg_facilities_updated_at             BEFORE UPDATE ON facilities             FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE TRIGGER trg_bookings_updated_at               BEFORE UPDATE ON bookings               FOR EACH ROW EXECUTE FUNCTION set_updated_at();
-- KAN-14: cel mult `capacity` rezervări active suprapuse la aceeași facilitate.
CREATE TRIGGER trg_bookings_capacity
    BEFORE INSERT OR UPDATE OF facility_id, start_time, end_time, status ON bookings
    FOR EACH ROW WHEN (NEW.status = 'confirmed')
    EXECUTE FUNCTION check_booking_capacity();
CREATE TRIGGER trg_blocked_slots_updated_at          BEFORE UPDATE ON blocked_slots          FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE TRIGGER trg_waitlist_entries_updated_at       BEFORE UPDATE ON waitlist_entries       FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE TRIGGER trg_notifications_updated_at          BEFORE UPDATE ON notifications          FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE TRIGGER trg_university_activities_updated_at  BEFORE UPDATE ON university_activities  FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE TRIGGER trg_incidents_updated_at              BEFORE UPDATE ON incidents              FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE TRIGGER trg_notification_deliveries_updated_at BEFORE UPDATE ON notification_deliveries FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE TRIGGER trg_payments_updated_at               BEFORE UPDATE ON payments               FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE TRIGGER trg_admin_preferences_updated_at      BEFORE UPDATE ON admin_preferences      FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE TRIGGER trg_notification_preferences_updated_at BEFORE UPDATE ON notification_preferences FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE TRIGGER trg_facility_ratings_updated_at       BEFORE UPDATE ON facility_ratings       FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE TRIGGER trg_facility_reports_updated_at       BEFORE UPDATE ON facility_reports       FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE TRIGGER trg_monthly_report_emails_updated_at  BEFORE UPDATE ON monthly_report_emails  FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE TRIGGER trg_auth_sessions_updated_at  BEFORE UPDATE ON auth_sessions  FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE TRIGGER trg_push_devices_updated_at  BEFORE UPDATE ON push_devices  FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE TRIGGER trg_audit_log_append_only             BEFORE UPDATE OR DELETE ON audit_log    FOR EACH ROW EXECUTE FUNCTION prevent_audit_log_change();
