# Baza de date

PostgreSQL 16. Structura este versionată cu **Alembic** (`database/alembic/`), iar `database/schema.sql` descrie
aceeași structură într-un singur fișier, ușor de citit. Un test (`tests/test_alembic.py`) verifică la fiecare rulare
că cele două sunt identice.

## Cuprins

1. [Tabelele](#1-tabelele)
2. [Diagrama](#2-diagrama)
3. [Reguli garantate de baza de date](#3-reguli-garantate-de-baza-de-date)
4. [Migrări Alembic](#4-migrări-alembic)
5. [Datele de pornire](#5-datele-de-pornire)
6. [Baze create înainte de Alembic](#6-baze-create-înainte-de-alembic)

## 1. Tabelele

| Tabel | Ce păstrează |
|---|---|
| `users` | conturile: e-mail, nume, rol (`student`, `professor`, `external`, `administrator`), starea accesului, ultima autentificare, parola (hash) și blocarea după parole greșite |
| `facilities` | facilitățile: tip, capacitate, program, sporturi, dotări, prețuri, activă / dezactivată |
| `bookings` | rezervările: intervalul, starea, anularea (cine și de ce), mutarea (`replaced_booking_id`), tariful și prețul, reminderul |
| `blocked_slots` | intervalele care nu pot fi rezervate: aparițiile activităților USV și închiderile de mentenanță |
| `university_activities` | cursurile și evenimentele USV, cu repetarea săptămânală |
| `incidents` | închiderile de mentenanță, cu impactul salvat și deblocarea anticipată |
| `waitlist_entries` | lista de așteptare și ofertele |
| `notifications` | notificările din aplicație |
| `notification_deliveries` | livrarea notificărilor pe e-mail / SMS / push, cu reîncercări |
| `notification_preferences` | preferințele de notificare ale utilizatorilor |
| `payments`, `refunds` | plățile rezervărilor și rambursările |
| `audit_log` | jurnalul de acțiuni (se poate doar adăuga) |
| `admin_preferences` | preferințele administratorilor (doar notificările în aplicație) |
| `facility_ratings` | evaluările facilităților după rezervare (KAN-107, KAN-108) |
| `facility_reports` | sesizările utilizatorilor, cu fotografie opțională (KAN-107, KAN-109) |
| `monthly_report_emails` | trimiterile raportului lunar către administratori (KAN-113) |
| `auth_sessions` | sesiunile de autentificare: amprenta token-ului de reînnoire, expirarea, deconectarea |
| `alembic_version` | revizia Alembic la care este baza (gestionată de Alembic) |

Convenții: orele se păstrează ca timp local (Europe/Bucharest), fără fus orar; sumele sunt `numeric(8, 2)`, în lei;
`created_at` / `updated_at` sunt completate automat (un trigger actualizează `updated_at`); tipurile enumerate
(`user_role`, `booking_status`, `payment_status` etc.) au aceleași valori ca în cod (`app/models/enums.py`).

## 2. Diagrama

GitHub afișează diagrama ca imagine. Sunt trecute doar legăturile principale.

```mermaid
erDiagram
    users ||--o{ bookings : "rezervă"
    facilities ||--o{ bookings : "are"
    bookings |o--o{ bookings : "mutare (replaced_booking_id)"
    facilities ||--o{ blocked_slots : "are"
    university_activities |o--o{ blocked_slots : "apariții"
    incidents |o--o{ blocked_slots : "închidere"
    facilities ||--o{ university_activities : "găzduiește"
    facilities ||--o{ incidents : "este închisă prin"
    users ||--o{ waitlist_entries : "așteaptă"
    facilities ||--o{ waitlist_entries : "pentru"
    users ||--o{ notifications : "primește"
    notifications ||--o{ notification_deliveries : "livrată pe"
    users ||--o| notification_preferences : "alege"
    bookings ||--o| payments : "plătită prin"
    payments ||--o{ refunds : "rambursată prin"
    bookings ||--o| facility_ratings : "evaluată prin"
    users ||--o{ facility_reports : "trimite"
    facilities ||--o{ facility_reports : "despre"
    users ||--o| admin_preferences : "alege"
    users ||--o{ monthly_report_emails : "primește"
    users ||--o{ auth_sessions : "se autentifică prin"
    users |o--o{ audit_log : "autor / cont vizat"

    users {
        int id PK
        varchar email UK
        user_role role
        access_status access_status
    }
    facilities {
        int id PK
        varchar name
        int capacity
        time opening_time
        time closing_time
        numeric full_price
        numeric reduced_price
        bool is_active
    }
    bookings {
        int id PK
        int user_id FK
        int facility_id FK
        timestamp start_time
        timestamp end_time
        booking_status status
        price_tier price_tier
        numeric price
    }
    payments {
        int id PK
        int booking_id FK "unic"
        numeric amount
        payment_status status
        varchar receipt_number
    }
    facility_ratings {
        int id PK
        int booking_id FK "unic"
        smallint score
        varchar comment
    }
    facility_reports {
        int id PK
        int user_id FK
        int facility_id FK
        report_status status
        bytea photo
    }
    audit_log {
        bigint id PK
        audit_event_type type
        int actor_user_id FK
        timestamp occurred_at
    }
```

## 3. Reguli garantate de baza de date

Regulile importante sunt și constrângeri în PostgreSQL, deci nicio scriere (nici un script, nici pgAdmin, nici două
cereri simultane) nu le poate ocoli.

### Tabelele de administrare (KAN-13)

| Tabel | Ce păstrează | Reguli în baza de date |
|---|---|---|
| `university_activities` | cursurile și evenimentele USV (nume, tip `course`/`event`, organizator, mesaj în calendar, repetare `none`/`weekly` până la `recurrence_until`, `published`/`cancelled`) | interval valid; nume ≥ 3 caractere; `weekly` cere ultima zi (cel puțin ziua primei apariții), `none` nu o are; `cancelled` ⇔ `cancelled_at` completat |
| `incidents` | închiderile de mentenanță (tip, motiv public ≤ 300, notă internă ≤ 500, perioadă, canale de notificare, contoarele salvate la confirmare, deblocarea anticipată) | interval valid; motiv public ≥ 5 caractere; canale doar `push`/`email`/`sms`/`in_app`; contoare ≥ 0 și cote restituite ≤ rezervări afectate; `reopened_early` ⇔ `reopened_at`, `reopened_from`, `reopened_by_user_id` completate, iar `reopened_from` e în interiorul perioadei |
| `audit_log` | jurnalul de acțiuni: cine (`actor_user_id`, NULL = sistemul), ce (`type`, `title`, `description`, `result`, `reference`) și când (`occurred_at`), plus legături opționale la cont vizat, facilitate, incident, activitate | **se poate doar adăuga**: un trigger refuză `UPDATE` și `DELETE` |

Legături:

- `blocked_slots.activity_id` / `blocked_slots.incident_id`: de unde vine blocarea (cel mult una). Fiecare apariție
  a unei activități și fiecare închidere este un rând în `blocked_slots`, deci calendarul public le blochează
  automat, fără cod nou.
- `notifications.incident_id`: notificarea trimisă la o închidere (Swagger: `related.incidentId`).

Codurile afișate („ACT-122”, „INC-204”) se calculează din `id` (`UniversityActivity.code`, `Incident.code`).

### Capacitatea facilităților (KAN-14)

La o facilitate pot exista în același timp cel mult `capacity` rezervări active (1 la teren, 4 culoare la bazin
etc.). Aplicația verifică regula înainte de salvare (`SLOT_ALREADY_BOOKED`); acum o garantează și PostgreSQL,
pentru orice scriere: cereri simultane, scripturi sau modificări din pgAdmin.

- Triggerul `trg_bookings_capacity` (funcția `check_booking_capacity()`) pornește la `INSERT` și la schimbarea
  facilității, intervalului sau stării unei rezervări active. Blochează rândul facilității, numără rezervările
  active care se suprapun (fără rezervarea însăși) și refuză dacă s-ar depăși capacitatea.
- Eroarea are codul `23P01` (`exclusion_violation`) și constrângerea `bookings_capacity`; API-ul o întoarce ca
  `409 SLOT_ALREADY_BOOKED` (cu `waitlistAvailable`), la fel ca verificarea aplicației.
- Intervalele lipite (10:00–11:00 și 11:00–12:00) sunt permise; rezervările anulate nu ocupă loc.
- Două tranzacții simultane pe același interval: a doua așteaptă blocarea facilității și este refuzată după
  commit-ul primei (`tests/test_booking_capacity.py`).

### Evaluări și sesizări (KAN-107)

- **`facility_ratings`**: nota 1–5 (`ck_ratings_score`), cel mult **o evaluare per rezervare**
  (`uq_ratings_booking`), comentariul nu poate fi doar spații. Utilizatorul și facilitatea se iau din rezervare.
- **`facility_reports`**: descrierea are cel puțin 10 caractere; fotografia este JPEG, PNG sau WebP, de cel mult
  2 MB, și are mereu tipul ei (`ck_reports_photo*`); `resolved_at` există doar pentru starea `resolved`
  (`ck_reports_resolved`). Fotografia nu se încarcă odată cu listele (coloană citită la cerere).

### Alte reguli

- `audit_log` se poate doar adăuga: un trigger refuză `UPDATE` și `DELETE`.
- `payments`: o plată per rezervare; suma > 0; rambursarea nu poate depăși suma; o plată încasată are `paid_at`.
- `monthly_report_emails`: un rând per (lună, administrator), deci raportul lunar pleacă o singură dată.
- `auth_sessions`: se păstrează doar amprenta SHA-256 a token-ului de reînnoire (`refresh_token_hash`, unică, 64 de
  caractere hexazecimale – `ck_auth_sessions_hash`), plus amprenta celui anterior (`previous_token_hash`), ca
  refolosirea unui token rotit să fie recunoscută. `revoked_at` și `revoked_reason` (`logout`, `reuse`, `suspended`, `password_changed`,
  `limit`) sunt fie amândouă completate, fie amândouă goale (`ck_auth_sessions_revoked`). Sesiunile vechi le
  șterge procesul din fundal.
- Ștergerea unui utilizator îi șterge și sesiunile (`ON DELETE CASCADE`).
- `users.password_hash`: hash scrypt pentru conturile USV cu parolă (`scrypt$…`) sau un marcaj pentru conturile doar
  SSO (`!sso-fara-parola`, `!seed-fara-login`), care nu se potrivește cu nicio parolă. `failed_login_attempts` (≥ 0,
  `ck_users_failed_logins`) și `login_locked_until` țin blocarea după prea multe parole greșite.

## 4. Migrări Alembic

Schema bazei de date este versionată cu Alembic. Configurarea este în `alembic.ini`, migrările în
`database/alembic/versions/`. Adresa bazei se citește din `DATABASE_URL` (fișierul `.env`), nu din
`alembic.ini`, deci parola nu ajunge pe GitHub. Comenzile se rulează din folderul proiectului, cu `.venv` activat:

| Comandă | Ce face |
|---|---|
| `alembic upgrade head` | aplică migrările care lipsesc (pe o bază goală creează toată schema) |
| `alembic current` | arată revizia la care este baza (`… (head)` = la zi) |
| `alembic history` | lista migrărilor |
| `alembic stamp 0001` | marchează o bază creată înainte fără Alembic ca fiind la revizia 0001, fără să schimbe nimic (apoi `alembic upgrade head`) |
| `alembic upgrade head --sql` | afișează SQL-ul migrărilor, fără să se conecteze la bază |

- **Revizia `0001` – schema inițială**: rulează `database/alembic/sql/0001_schema_initiala.sql`, o copie fixă a
  `schema.sql` **fără instrucțiunile DROP**: migrarea nu șterge niciodată date. Toate instrucțiunile sunt într-o
  singură tranzacție: la o eroare nu rămâne nimic creat pe jumătate.
- **Protecție pentru bazele existente**: dacă baza are deja tabele create fără Alembic (cu `schema.sql` în
  pgAdmin), `alembic upgrade head` se oprește cu un mesaj și nu schimbă nimic. O astfel de bază, cu toate
  scripturile din `database/migrations/` rulate, se marchează o singură dată cu `alembic stamp 0001`; de
  atunci încolo se folosește `alembic upgrade head`.
- **Revenirea** (`alembic downgrade base`) sub schema inițială nu este permisă: ar șterge toate datele.
- **Datele de pornire** nu fac parte din migrări: după `alembic upgrade head` pe o bază nouă se rulează
  `database/seed.sql`.
- **Reviziile**: `0001` – schema inițială; `0002` – tabelele pentru evaluări și sesizări (KAN-107); `0003` –
  valorile noi pentru notificările și jurnalul sesizărilor (KAN-109); `0004` – trimiterile raportului lunar (KAN-113);
  `0005` – notificările administratorilor doar în aplicație (scoate opțiunile pe e-mail din `admin_preferences`,
  adaugă categoriile `facility_report_new` și `delivery_failed`); `0006` – sesiunile de autentificare
  (`auth_sessions`); `0007` – autentificarea cu parolă (`users.failed_login_attempts`, `users.login_locked_until`).
- **O schimbare nouă de schemă**: `alembic revision -m "descriere" --rev-id 0008` creează fișierul migrării;
  aceeași schimbare se face și în `database/schema.sql`. `alembic revision --autogenerate` compară cu modelele
  SQLAlchemy, dar nu vede triggerele și funcțiile, deci o migrare generată se verifică de mână.
- **Scripturile vechi din `database/migrations/`** (2026-11-19 … 2026-12-11) sunt incluse toate în revizia
  `0001`: ea creează direct structura la care ajungi după rularea lor, deci pe o bază nouă nu mai trebuie
  rulate. Rămân în proiect doar pentru bazele create înainte de Alembic: se rulează cele care lipsesc, apoi
  `alembic stamp 0001`. În acest folder **nu se mai adaugă scripturi noi**; orice schimbare de structură este
  de acum o migrare Alembic (`0002`, `0003` …).
- **Testele rulează pe o bază creată de Alembic** (KAN-88): la fiecare rulare `pytest`, baza `_test` se golește
  și se recreează cu `alembic upgrade head`, apoi cu `seed.sql`, ca la o instalare nouă. Dacă o migrare are o
  greșeală, testele pică imediat.
- `tests/test_alembic.py` mai verifică:
  - migrările, rulate într-o schemă separată, dau exact aceleași coloane, tipuri enumerate, constrângeri,
    indexuri, triggere și funcții ca `schema.sql` (rulat în altă schemă). Dacă cineva schimbă `schema.sql`
    fără o migrare Alembic (sau invers), testul pică și spune unde e diferența;
  - a doua rulare nu schimbă nimic, `seed.sql` se încarcă pe schema creată, o bază cu tabele create fără
    Alembic este refuzată fără nicio modificare, revenirea sub `0001` este refuzată;
  - `alembic.ini` nu are diacritice (pe Windows ar da `UnicodeDecodeError`).
  Totul rulează într-o tranzacție anulată la final, deci nu rămâne nimic în urmă.

## 5. Datele de pornire

`database/seed.sql` se rulează o dată pe o bază nouă (după `alembic upgrade head`; Docker o face singur). Conținutul:

| Cont | Rol |
|---|---|
| `andrei.munteanu@student.usv.ro` | student |
| `daria.stan@student.usv.ro` | student |
| `elena.rusu@usm.ro` | cadru didactic |
| `admin@usm.ro` | administrator |
| `vlad.ciobanu@example.com` | public extern |

Conturile nu au parolă: autentificarea se face prin SSO-ul simulat sau, după `python -m app.cli seteaza-parola <email>`,
cu e-mail și parolă (vezi [README](../README.md#autentificare-pentru-testare)). Administratorul este `admin@usm.ro`
(adresă de cadru didactic, ca să fie acceptată de pagina „Cont USV” din frontend).

| Facilitate | Capacitate | Preț întreg / redus (lei / oră) |
|---|---|---|
| Teren | 1 | 250 / 125 |
| Sală fitness | 1 | 250 / 125 |
| Bazin | 4 (culoare) | 60 / 30 |
| Sală de sport | 1 | 250 / 125 |

Alte fișiere: `database/demo_payments.sql` (4 rezervări pentru mâine cu plăți, pentru paginile de administrare;
doar pentru demo) și `database/exemple/orar_exemplu.csv` (un orar de exemplu pentru importul din CSV).

## 6. Baze create înainte de Alembic

Pe o bază nouă **nu** este nevoie de nimic din această secțiune: `alembic upgrade head` creează totul.

O bază creată înainte de Alembic (cu `schema.sql` în pgAdmin) se aduce la zi astfel:

1. rulează în pgAdmin, **în ordinea din nume**, scripturile din `database/migrations/` pe care nu le-ai rulat
   (toate se pot rula de mai multe ori fără erori):

   | Script | Ce adaugă |
   |---|---|
   | `2026-11-19_booking_cancellation.sql` | motivul și autorul anulării |
   | `2026-11-20_waitlist.sql` | lista de așteptare |
   | `2026-12-03_admin_tables.sql` | activitățile USV, închiderile de mentenanță, jurnalul |
   | `2026-12-03_incident_reopen_from_start.sql` | redeschiderea de la începutul blocării |
   | `2026-12-04_facility_admin.sql` | descrierea, sporturile, dotările și programul facilităților |
   | `2026-12-04_reports_preferences.sql` | preferințele administratorilor |
   | `2026-12-04_user_access.sql` | starea accesului și ultima autentificare |
   | `2026-12-10_booking_emails.sql` | reminderul rezervărilor |
   | `2026-12-10_notification_deliveries.sql` | livrarea notificărilor |
   | `2026-12-10_payments.sql` | plățile, rambursările, prețurile facilităților |
   | `2026-12-10_professor_domain.sql` | conturile cadrelor didactice pe `@usm.ro` |
   | `2026-12-10_release_early.sql` | eliberarea anticipată |
   | `2026-12-10_user_payments.sql` | tariful și prețul pe rezervări |
   | `2026-12-11_booking_capacity.sql` | regula de capacitate (la final: o interogare care arată depășirile existente) |
   | `2026-12-11_facility_prices.sql` | prețurile actuale ale facilităților |
   | `2026-12-11_notification_preferences.sql` | preferințele de notificare |
   | `2026-12-11_notifications_unread.sql` | indexul notificărilor necitite |

2. marchează baza pentru Alembic: `alembic stamp 0001`;
3. aplică migrările de după: `alembic upgrade head`.

O bază creată cu `schema.sql` **actual** are deja totul: se marchează direct cu `alembic stamp head`.
În `database/migrations/` nu se mai adaugă scripturi: orice schimbare nouă de structură este o migrare Alembic.
