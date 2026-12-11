-- =====================================================================
-- Date de test. Rulează DUPĂ schema.sql, în același Query Tool.
-- Parolele sunt valori de umplutură: autentificarea reală vine în Epic 3.
-- =====================================================================

INSERT INTO users (email, first_name, last_name, password_hash, role) VALUES
    ('andrei.munteanu@student.usv.ro', 'Andrei',        'Munteanu', '!seed-fara-login', 'student'),
    ('daria.stan@student.usv.ro',      'Daria',         'Stan',     '!seed-fara-login', 'student'),
    ('elena.rusu@usm.ro',              'Elena',         'Rusu',     '!seed-fara-login', 'professor'),
    ('admin@usv.ro',                   'Administrator', 'Baza Sportiva', '!seed-fara-login', 'administrator'),
    ('vlad.ciobanu@example.com',       'Vlad',          'Ciobanu',  '!seed-fara-login', 'external');

-- Prețurile (lei / interval de 60 de minute): întreg și redus. Sunt valori de exemplu;
-- administratorul le schimbă din aplicație.
INSERT INTO facilities (name, type, capacity, location, description, sports, amenities,
                        full_price, reduced_price) VALUES
    ('Teren',         'football_field', 1, 'Campus USV',
     'Teren de fotbal · Vestiare · Nocturnă',
     ARRAY['football'], ARRAY['changing_rooms', 'floodlights'], 250.00, 125.00),
    ('Sală fitness',  'gym',            1, 'Campus USV',
     'Aparate cardio · Greutăți · Vestiare',
     ARRAY['fitness'], ARRAY['changing_rooms', 'showers', 'cardio', 'weights'], 250.00, 125.00),
    ('Bazin',         'swimming_pool',  4, 'Campus USV',   -- 4 culoare = 4 rezervări simultane
     'Bazin acoperit · Culoare de înot · Vestiare',
     ARRAY['swimming'], ARRAY['changing_rooms', 'showers', 'swim_lanes', 'accessibility'],
     60.00, 30.00),
    ('Sală de sport', 'sports_hall',    1, 'Campus USV',
     'Sală polivalentă · Baschet · Volei',
     ARRAY['basketball', 'volleyball'],
     ARRAY['changing_rooms', 'bleachers', 'sports_flooring', 'accessibility'], 250.00, 125.00);
