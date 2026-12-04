-- =====================================================================
-- Migrare KAN-82: administrarea facilităților.
--   * facilities: descriere, imagine, sporturi, dotări și program (deschidere /
--     închidere) pe fiecare facilitate; până acum erau deduse din tip, iar
--     programul era același pentru toate (08:00–21:00);
--   * audit_event_type: facility_created, facility_updated, facility_deactivated.
-- Facilitățile existente primesc aceleași valori pe care le afișa aplicația
-- până acum (sporturi, dotări și descriere după tip, program 08:00–21:00).
-- Rulează în pgAdmin 4 -> Query Tool pe baza `db_campus_sports`.
-- Poate fi rulată de mai multe ori fără erori.
-- =====================================================================

ALTER TYPE audit_event_type ADD VALUE IF NOT EXISTS 'facility_created';
ALTER TYPE audit_event_type ADD VALUE IF NOT EXISTS 'facility_updated';
ALTER TYPE audit_event_type ADD VALUE IF NOT EXISTS 'facility_deactivated';

ALTER TABLE facilities ADD COLUMN IF NOT EXISTS description  varchar(500);
ALTER TABLE facilities ADD COLUMN IF NOT EXISTS image_url    varchar(500);
ALTER TABLE facilities ADD COLUMN IF NOT EXISTS sports       text[] NOT NULL DEFAULT '{}';
ALTER TABLE facilities ADD COLUMN IF NOT EXISTS amenities    text[] NOT NULL DEFAULT '{}';
ALTER TABLE facilities ADD COLUMN IF NOT EXISTS opening_time time   NOT NULL DEFAULT '08:00';
ALTER TABLE facilities ADD COLUMN IF NOT EXISTS closing_time time   NOT NULL DEFAULT '21:00';

-- Facilitățile fără sporturi (adică cele de dinainte de migrare) primesc valorile
-- deduse până acum din tip. O facilitate deja completată nu se mai atinge.
UPDATE facilities
SET sports = CASE type
        WHEN 'football_field' THEN ARRAY['football']
        WHEN 'gym'            THEN ARRAY['fitness']
        WHEN 'swimming_pool'  THEN ARRAY['swimming']
        ELSE                       ARRAY['basketball', 'volleyball']
    END,
    amenities = CASE type
        WHEN 'football_field' THEN ARRAY['changing_rooms', 'floodlights']
        WHEN 'gym'            THEN ARRAY['changing_rooms', 'showers', 'cardio', 'weights']
        WHEN 'swimming_pool'  THEN ARRAY['changing_rooms', 'showers', 'swim_lanes', 'accessibility']
        ELSE                       ARRAY['changing_rooms', 'bleachers', 'sports_flooring', 'accessibility']
    END,
    description = COALESCE(description, CASE type
        WHEN 'football_field' THEN 'Teren de fotbal · Vestiare · Nocturnă'
        WHEN 'gym'            THEN 'Aparate cardio · Greutăți · Vestiare'
        WHEN 'swimming_pool'  THEN 'Bazin acoperit · Culoare de înot · Vestiare'
        ELSE                       'Sală polivalentă · Baschet · Volei'
    END)
WHERE cardinality(sports) = 0;

-- O facilitate nouă trebuie să-și declare sporturile (nu există valoare implicită).
ALTER TABLE facilities ALTER COLUMN sports DROP DEFAULT;

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'ck_facilities_sports') THEN
        ALTER TABLE facilities ADD CONSTRAINT ck_facilities_sports CHECK (
            cardinality(sports) >= 1
            AND sports <@ ARRAY['football', 'fitness', 'swimming', 'basketball', 'volleyball',
                                'tennis']::text[]);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'ck_facilities_amenities') THEN
        ALTER TABLE facilities ADD CONSTRAINT ck_facilities_amenities CHECK (
            amenities <@ ARRAY['changing_rooms', 'showers', 'floodlights', 'accessibility', 'cardio',
                               'weights', 'swim_lanes', 'bleachers', 'sports_flooring']::text[]);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'ck_facilities_hours') THEN
        ALTER TABLE facilities ADD CONSTRAINT ck_facilities_hours CHECK (closing_time > opening_time);
    END IF;
END $$;
