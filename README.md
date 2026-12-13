# ProiectIP-Echipa2_Campus-Sports-Booking-Backend

Backend pentru rezervarea facilităților sportive USV (FastAPI + PostgreSQL).
Aplicația de bază cu **operații CRUD pentru entitatea `Booking`**.

## Cerințe

- Python 3.10+
- PostgreSQL 16 + pgAdmin 4

## Pornire (Windows / PyCharm)

1. **Mediu virtual și pachete**
   ```
   python -m venv .venv
   .venv\Scripts\activate
   pip install -r requirements-dev.txt
   ```
2. **Configurare** — copiază `.env.example` ca `.env`, pune parola ta de PostgreSQL și
   o cheie secretă pentru JWT (**obligatorie**, minim 32 de caractere; fără ea aplicația nu pornește):
   ```
   python -c "import secrets; print(secrets.token_urlsafe(48))"
   ```
   Rezultatul îl pui în `.env` la `JWT_SECRET=`. Cheia nu se urcă pe GitHub și e diferită pe fiecare mediu.
   După un `git pull`, rulează `pip install -r requirements-dev.txt` (au apărut PyJWT și Alembic).
3. **Baza de date** — în pgAdmin creează baza goală `db_campus_sports`, apoi, din folderul proiectului
   (terminalul din PyCharm, cu `.venv` activat):
   ```
   alembic upgrade head
   ```
   Comanda creează toate tabelele (migrările Alembic, vezi „Migrări Alembic (KAN-15, KAN-88)”). Apoi, în pgAdmin ->
   *Query Tool*, rulează `database/seed.sql` (utilizatorii și facilitățile de pornire).
   Varianta veche încă merge: `database/schema.sql` și apoi `database/seed.sql`, în *Query Tool*; după ea
   rulează o dată `alembic stamp head`, ca Alembic să știe că baza este la zi.
   Dacă ai deja baza creată și vrei să păstrezi datele, rulează doar scripturile din
   `database/migrations/`, în ordinea datei din nume (de exemplu `2026-11-19_booking_cancellation.sql`,
   care adaugă motivul și autorul anulării, `2026-12-03_admin_tables.sql`, cu tabelele pentru administrare,
   `2026-12-04_user_access.sql`, cu starea accesului utilizatorilor, `2026-12-04_facility_admin.sql`, cu
   sporturile, dotările și programul fiecărei facilități, sau `2026-12-04_reports_preferences.sql`, cu
   preferințele administratorilor), apoi marcheaz-o pentru Alembic cu `alembic stamp 0001` și rulează
   `alembic upgrade head` (migrările Alembic de după 0001).
4. **Pornire server**
   ```
   uvicorn app.main:app --reload
   ```
   Documentația interactivă (Swagger UI): http://localhost:8000/docs

## Teste

Rulează pe un PostgreSQL real, într-o bază separată. Creează în pgAdmin baza goală
`db_campus_sports_test` (la fiecare rulare se golește și se recreează automat: structura cu migrările
Alembic, datele din `database/seed.sql`), apoi:

```
pytest
```

Verificarea stilului (PEP 8): `ruff check .` și `ruff format --check .`

## API (prefix `/v1`)

Toate endpoint-urile cer antetul `Authorization: Bearer <JWT>`, **în afară de** `/health` și `/auth/sso/*`
(publice). Fără token valid răspunsul este `401`; cu token valid, dar fără rolul potrivit, `403`
(vezi „Protejarea endpoint-urilor după rol”).

**Cum obții un JWT ca să testezi:** deschide `http://localhost:8000/v1/auth/sso/login`, alege un cont
(student, cadru didactic sau administrator) și copiază `accessToken` din JSON. În Swagger UI
(`/docs`) apasă **Authorize** și lipește token-ul. Token-ul expiră în 60 de minute.

| Metodă | Cale | Descriere |
|---|---|---|
| GET | `/health` | Starea aplicației și a bazei de date (public) |
| GET | `/auth/sso/login?redirectTo=/facilitati` | Pornește autentificarea SSO: redirect 302 către furnizorul SSO (public) |
| GET | `/auth/sso/callback?code=&state=` | Încheie autentificarea: utilizatorul local cu rolul corect + JWT (public) |
| GET | `/facilities?q=&sport=&amenities=&date=&includeUnavailable=&page=&pageSize=` | Catalogul de facilități, cu filtre, stare și „următorul interval liber" |
| GET | `/facilities/{id}/availability?from=YYYY-MM-DD&to=YYYY-MM-DD` | Calendarul pe zile și ore (`free`, `booked`, `university_course`, `university_event`, `maintenance`, `past`, `closed`); implicit 7 zile de azi, maximum 14 |
| GET | `/facilities/{id}/next-free-slots?limit=5` | Următoarele intervale pe care utilizatorul curent le poate rezerva (KAN-27): în ordine cronologică, în următoarele 14 zile, fără cele trecute, blocate, pline sau în care are deja o rezervare; `limit` 1–20 |
| POST | `/bookings` | Creează rezervare (201, antet `Location`) |
| GET | `/bookings?scope=upcoming\|history\|all&status=&facilityId=&page=1&pageSize=20` | Rezervările mele |
| GET | `/bookings/{id}` | Detalii rezervare |
| PATCH | `/bookings/{id}` | Mută rezervarea în alt interval (nu e în Swagger) |
| POST | `/bookings/{id}/cancel` | Anulează rezervarea (rămâne în istoric), rambursează plata și oferă locul listei de așteptare; răspuns `{booking, quotaRestored, waitlistNotified, refund}` |
| POST | `/bookings/{id}/release-early` | Eliberează anticipat restul rezervării în desfășurare (KAN-40), cu `{"releaseFrom": "..."}`; vezi mai jos |
| GET | `/waitlist?status=` | Intrările mele pe lista de așteptare (cu `position`) |
| POST | `/waitlist` | Intră pe lista de așteptare a unui interval ocupat (201); `replaceBookingId` opțional = mutare |
| GET | `/waitlist/{id}` | Detaliile unei intrări |
| DELETE | `/waitlist/{id}` | Ieși de pe listă (204); dacă aveai o ofertă, trece la următorul |
| POST | `/waitlist/{id}/accept` | Acceptă oferta: rezervarea nouă o înlocuiește pe cea veche (200, `Booking`) |
| POST | `/waitlist/{id}/decline` | Refuză oferta („Păstrez ora”): oferta trece la următorul (204) |
| GET | `/users/me` | Profilul utilizatorului curent |
| PATCH | `/users/me` | Actualizează `firstName` și/sau `lastName` (rolul și e-mailul nu se schimbă) |
| orice | `/admin/*` | Doar administratori: `401` fără autentificare, `403` pentru ceilalți (endpoint-urile sunt descrise mai jos) |

Exemplu de creare:

```json
POST /v1/bookings        (antet: Authorization: Bearer <JWT>)
{ "facilityId": 3, "startTime": "2030-01-08T10:00:00+02:00", "endTime": "2030-01-08T11:00:00+02:00" }
```

### Autentificare cu SSO (KAN-19)

Fluxul este OpenID Connect, *Authorization Code + PKCE*, ca în Swagger:

1. `GET /auth/sso/login` generează un `state` semnat și `code_challenge` (PKCE) și redirecționează (302) la SSO.
2. SSO autentifică utilizatorul și îl trimite la `SSO_REDIRECT_URI` cu `code` și `state`.
3. `GET /auth/sso/callback` verifică `state`, schimbă `code` pe identitate (cu PKCE), creează sau actualizează
   utilizatorul local și întoarce `{accessToken, refreshToken, tokenType, expiresIn, user}`.

**SSO-ul real al universității nu este disponibil**, deci se folosește un furnizor **simulat** (`SSO_MODE=mock`, implicit),
cu același flux și aceeași logică de roluri. Încearcă-l: deschide în browser
`http://localhost:8000/v1/auth/sso/login`, alege un cont din lista „universității” și vei vedea JSON-ul cu `user.role` și
JWT-ul. Conturile simulate acoperă: student existent și student nou (contul se creează la prima autentificare),
cadru didactic, administrator, cont dezactivat (403) și cont fără afiliere USV (403). Furnizorul simulat este
pentru dezvoltare și demo, nu pentru producție; când universitatea oferă datele de conectare, se adaugă un
furnizor OIDC în `app/services/sso/` (restul codului rămâne neschimbat).

**Rolul** se recunoaște din identitatea instituțională (`app/services/sso/roles.py`): afilierea trimisă de SSO
(`faculty`/`employee`/`staff` → cadru didactic, `student` → student), iar dacă lipsește, domeniul e-mailului
(`@student.usv.ro` → student, `@usm.ro` → cadru didactic). Altfel contul nu este eligibil (403
`ACCOUNT_NOT_ELIGIBLE`). Rolul `administrator` nu se atribuie niciodată automat: îl păstrează doar conturile marcate
astfel în baza de date.

Bază de date existentă: rulează `database/migrations/2026-12-10_professor_domain.sql` (mută conturile cadrelor
didactice de pe `@usv.ro` pe `@usm.ro`, ca SSO să găsească același cont).

**JWT**: semnat HS256 cu `JWT_SECRET`; claim-uri `sub` (id utilizator), `role`, `exp` (+ `iat`, `token_use`);
valabilitate 60 de minute (`JWT_ACCESS_TTL_MINUTES`). Fiecare tip de token (acces, reînnoire, `state`, cod SSO) are o cheie
derivată proprie, deci nu pot fi folosite unul în locul altuia. `refreshToken` este emis, dar `/auth/refresh` și
`/auth/logout` nu sunt implementate încă.

Setări opționale în `.env`: `SSO_MODE`, `SSO_REDIRECT_URI` (implicit callback-ul backend-ului; pentru frontend,
ruta lui care apelează `/auth/sso/callback`), `JWT_ACCESS_TTL_MINUTES`, `JWT_REFRESH_TTL_DAYS`.

### Protejarea endpoint-urilor după rol (KAN-21)

Fiecare cerere trece prin `get_current_user` (`app/routers/dependencies.py`), care verifică JWT-ul:

| Situație | Răspuns |
|---|---|
| fără antet `Authorization`, schemă diferită de `Bearer`, token alterat, expirat, semnat cu altă cheie, de alt tip (de exemplu cel de reînnoire) sau al unui utilizator care nu mai există | `401` `UNAUTHENTICATED` (cu antetul `WWW-Authenticate: Bearer`) |
| token valid, dar rolul nu are voie | `403` `FORBIDDEN` |
| token valid și rol permis | cererea se execută |

* **Rolul se citește din baza de date**, nu din token. Un token care pretinde `administrator` nu dă drepturi
  unui student, iar un administrator retrogradat pierde accesul imediat, chiar dacă token-ul lui n-a expirat.
* **`/admin/*` este doar pentru administratori.** Garda (`require_admin`) este pusă pe routerul `/admin`
  (`app/routers/admin_router.py`), nu pe fiecare endpoint: orice endpoint de administrare adăugat acolo
  (Epic 9) este protejat automat. Până atunci, orice cale `/admin/...` răspunde `401` fără token, `403`
  unui ne-administrator (chiar și pe o cale care nu există, ca să nu aflăm ce există) și `404` unui administrator.
* **Alte reguli pe rol** se declară cu `Depends(require_roles(UserRole.PROFESSOR, UserRole.ADMINISTRATOR))`.
* **Endpoint-urile publice** sunt doar `/health`, `/auth/sso/login` și `/auth/sso/callback`. Un endpoint nou
  este protejat implicit (dacă declară `CurrentUser`); `tests/test_authorization.py` parcurge toate rutele
  din Swagger și pică dacă una nouă rămâne neprotejată din greșeală.
* Antetul provizoriu `X-User-Id` a fost **eliminat**: oricine ar fi putut pretinde că e administrator.

### Lista de așteptare (KAN-44, KAN-45, KAN-46)

1. **Înscriere** (`POST /waitlist`): doar pentru un interval **ocupat de rezervări**. Interval liber →
   `409 SLOT_IS_FREE_BOOK_DIRECTLY`; blocat (curs, eveniment, mentenanță) → `409 WAITLIST_NOT_AVAILABLE_FOR_BLOCKED_SLOT`;
   deja înscris → `409 ALREADY_ON_WAITLIST`; ai deja acel interval → `409 USER_ALREADY_BOOKED`. Ordinea în listă
   este ordinea înscrierii (`position`, 1 = primul). Calendarul arată `waitlistAvailable` și `waitlistCount`.
2. **Ofertă** (`app/services/waitlist_offers.py`): când un loc se eliberează (anulare, mutare cu `PATCH`, acceptarea
   unei mutări), primul din listă trece în `offered` și primește o notificare în aplicație (tabela `notifications`,
   categoria `waitlist_offer`). Fiecare loc liber se oferă unei singure persoane. Oferta e valabilă
   `WAITLIST_OFFER_TTL_MINUTES` (implicit 30), dar cel mult până la începutul intervalului; o ofertă expirată trece
   automat la următorul (verificat la fiecare cerere `/waitlist`).
3. **Acceptare** (`POST /waitlist/{id}/accept`): intervalul este reverificat. Dacă e liber, se creează rezervarea nouă
   (`replacedBookingId` = cea veche), iar cea veche este anulată: **mutarea înlocuiește, nu adaugă**, deci numărul de
   rezervări active (cota) rămâne același. Dacă locul a fost luat între timp → `409 SLOT_NO_LONGER_AVAILABLE`,
   rezervarea veche rămâne activă, iar utilizatorul rămâne pe listă pe același loc. Oferta expirată → `409 OFFER_EXPIRED`.
4. **Refuz** (`POST /waitlist/{id}/decline`): rezervarea existentă rămâne, oferta trece la următorul.
   Fără ofertă activă → `409 NO_ACTIVE_OFFER`.

Bază de date existentă: rulează `database/migrations/2026-11-20_waitlist.sql`.

### Baza de date și tabelele pentru administrare (KAN-13)

Tabelele noi pentru Epic 9 (administrare). Endpoint-urile care le folosesc vin în KAN-55…KAN-59.

| Tabel | Ce păstrează | Reguli în baza de date |
|---|---|---|
| `university_activities` | cursurile și evenimentele USV (nume, tip `course`/`event`, organizator, mesaj în calendar, repetare `none`/`weekly` până la `recurrence_until`, `published`/`cancelled`) | interval valid; nume ≥ 3 caractere; `weekly` cere ultima zi (cel puțin ziua primei apariții), `none` nu o are; `cancelled` ⇔ `cancelled_at` completat |
| `incidents` | închiderile de mentenanță (tip, motiv public ≤ 300, notă internă ≤ 500, perioadă, canale de notificare, contoarele salvate la confirmare, deblocarea anticipată) | interval valid; motiv public ≥ 5 caractere; canale doar `push`/`email`/`sms`/`in_app`; contoare ≥ 0 și cote restituite ≤ rezervări afectate; `reopened_early` ⇔ `reopened_at`, `reopened_from`, `reopened_by_user_id` completate, iar `reopened_from` e în interiorul perioadei |
| `audit_log` | jurnalul de acțiuni: cine (`actor_user_id`, NULL = sistemul), ce (`type`, `title`, `description`, `result`, `reference`) și când (`occurred_at`), plus legături opționale la cont vizat, facilitate, incident, activitate | **se poate doar adăuga**: un trigger refuză `UPDATE` și `DELETE` |

Legături noi în tabelele existente:

- `blocked_slots.activity_id` / `blocked_slots.incident_id`: de unde vine blocarea (cel mult una). Fiecare apariție
  a unei activități și fiecare închidere este un rând în `blocked_slots`, deci calendarul public le blochează
  automat, fără cod nou.
- `notifications.incident_id`: notificarea trimisă la o închidere (Swagger: `related.incidentId`).

Codurile afișate („ACT-122”, „INC-204”) se calculează din `id` (`UniversityActivity.code`, `Incident.code`).

Bază de date existentă: rulează `database/migrations/2026-12-03_admin_tables.sql` (după `2026-11-20_waitlist.sql`).
Scriptul poate fi rulat de mai multe ori și produce aceeași structură ca `schema.sql`.

Diagrama ERD (GitHub o afișează ca imagine):

```mermaid
erDiagram
    users ||--o{ bookings : "rezervă"
    facilities ||--o{ bookings : "are"
    bookings |o--o{ bookings : "replaced_booking_id"
    users ||--o{ blocked_slots : "creează"
    facilities ||--o{ blocked_slots : "are"
    university_activities |o--o{ blocked_slots : "apariții"
    incidents |o--o{ blocked_slots : "blocare"
    facilities ||--o{ university_activities : "găzduiește"
    users ||--o{ university_activities : "creează"
    facilities ||--o{ incidents : "este închisă prin"
    users ||--o{ incidents : "creează / redeschide"
    users ||--o{ waitlist_entries : "așteaptă"
    facilities ||--o{ waitlist_entries : "pentru"
    bookings |o--o{ waitlist_entries : "replace_booking_id"
    users ||--o{ notifications : "primește"
    bookings |o--o{ notifications : "despre"
    waitlist_entries |o--o{ notifications : "despre"
    incidents |o--o{ notifications : "despre"
    users |o--o{ audit_log : "autor / cont vizat"
    facilities |o--o{ audit_log : "despre"
    incidents |o--o{ audit_log : "despre"
    university_activities |o--o{ audit_log : "despre"

    users {
        int id PK
        varchar email UK
        varchar first_name
        varchar last_name
        user_role role
    }
    facilities {
        int id PK
        varchar name
        facility_type type
        int capacity
        varchar location
        bool is_active
    }
    bookings {
        int id PK
        int user_id FK
        int facility_id FK
        timestamp start_time
        timestamp end_time
        booking_status status
        cancellation_source cancelled_by
        varchar cancel_reason
        int replaced_booking_id FK
    }
    blocked_slots {
        int id PK
        int facility_id FK
        int created_by_user_id FK
        timestamp start_time
        timestamp end_time
        block_reason reason
        int activity_id FK "nou"
        int incident_id FK "nou"
    }
    university_activities {
        int id PK "nou"
        varchar name
        activity_type type
        int facility_id FK
        varchar organizer
        timestamp start_time
        timestamp end_time
        recurrence_frequency recurrence
        date recurrence_until
        varchar calendar_message
        activity_status status
        int created_by_user_id FK
        timestamp cancelled_at
    }
    incidents {
        int id PK "nou"
        int facility_id FK
        incident_type type
        incident_status status
        varchar public_reason
        varchar internal_note
        timestamp start_time
        timestamp end_time
        varchar_array notify_channels
        int affected_bookings
        int quotas_refunded
        int notified_users
        int created_by_user_id FK
        timestamp reopened_at
        timestamp reopened_from
        int reopened_by_user_id FK
    }
    waitlist_entries {
        int id PK
        int user_id FK
        int facility_id FK
        timestamp start_time
        timestamp end_time
        waitlist_status status
        int replace_booking_id FK
        timestamp offer_expires_at
    }
    notifications {
        int id PK
        int user_id FK
        notification_category category
        varchar title
        text body
        int booking_id FK
        int waitlist_entry_id FK
        int incident_id FK "nou"
        timestamp read_at
    }
    audit_log {
        bigint id PK "nou"
        timestamp occurred_at
        audit_event_type type
        varchar title
        varchar description
        varchar result
        varchar reference
        int actor_user_id FK
        int target_user_id FK
        int facility_id FK
        int incident_id FK
        int activity_id FK
    }
```

### Activități ale universității (KAN-55)

Doar administratori. O activitate (curs `course` / eveniment `event`) are **prioritate absolută**: fiecare apariție
este un rând în `blocked_slots` (cu `activity_id`), deci intervalul **nu mai poate fi rezervat**
(`409 SLOT_BLOCKED_BY_UNIVERSITY_ACTIVITY`) și nici nu se poate intra pe lista de așteptare pentru el.

| Endpoint | Ce face |
|---|---|
| `GET /admin/activities` | lista (filtre `from`, `to`, `facilityId`, `type`, paginare) – activitățile cu apariții în perioadă |
| `POST /admin/activities/preview` | rezervările afectate și suprapunerile, **fără să modifice nimic**; `?activityId=` (extensie) la editare, ca activitatea să nu se suprapună cu ea însăși |
| `POST /admin/activities` | publică (201, `Location`) |
| `GET /admin/activities/{id}` | detaliile |
| `PUT /admin/activities/{id}` | editează (aceleași reguli ca la creare) |
| `DELETE /admin/activities/{id}?scope=` | eliberează **doar aparițiile viitoare**: `this_occurrence` (următoarea) sau `this_and_following` / `series` (toate); 204 |

Reguli:

- intervalul este în aceeași zi, la ore fixe, în programul facilității (KAN-82) și nu a început → altfel `422 INVALID_TIME_RANGE`;
- repetarea `weekly` cere `until` (cel puțin ziua primei apariții, cel mult 26 de săptămâni) → altfel `422 INVALID_RECURRENCE`;
  aparițiile sunt în aceeași zi a săptămânii, până la `until` inclusiv;
- suprapunere cu altă activitate sau cu o blocare de mentenanță → `409 ACTIVITY_OVERLAPS_ACTIVITY` (nu se poate forța);
- rezervări active suprapuse → `409 ACTIVITY_CONFLICTS_WITH_BOOKINGS` cu `extensions.affectedBookings`; retrimis cu
  `resolveConflicts=true`, rezervările sunt anulate (`cancelledBy = university_activity`, motivul în `cancelReason`) și
  fiecare titular primește o notificare în aplicație (categoria `university_activity`). Rezervările trecute nu se ating;
- o activitate **începută** își poate schimba doar detaliile și ora de sfârșit (facilitatea, prima apariție și repetarea
  rămân → altfel `422 ACTIVITY_ALREADY_STARTED`); o activitate anulată nu se mai editează (`409 ACTIVITY_CANCELLED`);
- la anulare, apariția în desfășurare rămâne; fără apariții viitoare → `409 ACTIVITY_ALREADY_ENDED`. Când nu mai rămâne
  nicio apariție viitoare, activitatea devine `cancelled`. O apariție anulată individual rămâne anulată și după o editare;
- facilitatea este blocată (`SELECT … FOR UPDATE`) pe durata verificării, ca o rezervare simultană să nu se strecoare;
- jurnal (KAN-59): `activity_created`, `activity_updated`, `activity_cancelled`, plus `booking_cancelled` și
  `notification_sent` pentru fiecare rezervare anulată – totul în aceeași tranzacție.

Neimplementat încă: restituirea cotei (cota lunară nu există încă), informarea organizatorului (este un text, nu un cont)
și oferirea intervalelor eliberate listei de așteptare (pe un interval blocat nu se poate intra pe listă).

### Importul orarului universitar din CSV (KAN-106)

Doar administratori. Orarul semestrului se încarcă dintr-un fișier CSV, în doi pași: verificare, apoi import.
Corpul cererii este **conținutul fișierului**, cu `Content-Type: text/csv` (în Swagger: se lipește textul).

- `POST /admin/activities/import/preview` – verifică fiecare rând, **fără nicio modificare**. Fiecare rând are
  `status`: `ok`, `conflict` (rezervări suprapuse: `affectedBookings`) sau `error` (motivele în română, în `errors`).
  Totaluri: `okRows`, `conflictRows`, `errorRows`, `canImport`, `affectedBookings`, `paymentsToRefund`, `refundTotal`.
- `POST /admin/activities/import?resolveConflicts=` – creează toate activitățile **într-o singură tranzacție**
  (totul sau nimic): rânduri cu erori → 422 `IMPORT_HAS_ERRORS` (cu rândurile și motivele); rezervări suprapuse
  fără `resolveConflicts=true` → 409 `ACTIVITY_CONFLICTS_WITH_BOOKINGS`; cu `true` rezervările sunt anulate,
  titularii anunțați și plățile rambursate, ca la adăugarea manuală. Răspuns 201: `created`, `cancelledBookings`,
  `activities`. În jurnal, fiecare activitate apare cu „· import CSV”.
- **Formatul**: antetul `nume;tip;facilitate;organizator;data;ora_inceput;ora_sfarsit;repetare;pana_la;mesaj_calendar`
  (ultimele trei opționale; numele coloanelor pot avea diacritice și spații). Separator `;` sau `,`; UTF-8 sau
  Windows-1250 (exportul CSV din Excel). `tip`: `curs` / `eveniment`; `facilitate`: id-ul sau numele (fără să
  conteze diacriticele și literele mari); `data` / `pana_la`: `AAAA-LL-ZZ` sau `ZZ.LL.AAAA`; orele `HH:MM`;
  `repetare`: gol / `o data` sau `saptamanal` (cu `pana_la`). Exemplu: `database/exemple/orar_exemplu.csv`.
- **Reguli**: aceleași ca la adăugarea manuală (ore fixe în programul facilității, în viitor, repetare de cel mult
  26 de săptămâni, fără suprapuneri cu alte activități sau cu mentenanța), plus: două rânduri din fișier nu se pot
  suprapune la aceeași facilitate. Limite: 512 KB (413 `FILE_TOO_LARGE`), 500 de rânduri (422 `TOO_MANY_ROWS`);
  antet greșit → 422 `INVALID_CSV_HEADER` (cu `missingColumns`); fișier gol → 422 `EMPTY_FILE`.

### Rezervările campusului și lista de așteptare (KAN-80)

Doar administratori.

| Endpoint | Ce face |
|---|---|
| `GET /admin/bookings?tab=&q=&facilityId=&userId=&from=&to=&page=&pageSize=` | filele `upcoming` (active, neîncheiate – cele mai apropiate întâi), `history` (încheiate – cele mai recente întâi), `cancelled` (cele mai recent anulate întâi); `counts` = contoarele filelor și al listei de așteptare, cu aceleași filtre |
| `GET /admin/bookings/export?tab=&facilityId=&from=&to=&format=csv` | fila ca CSV pentru Excel (cel mult 10 000 de rânduri, `Cache-Control: no-store`); `format=xlsx` nu este implementat încă (400) |
| `GET /admin/bookings/{id}` | rezervarea + `history` (intrările din jurnal cu codul ei, cronologic), `userQuota` (cota lunară a titularului), `usesIncludedQuota`, `quotaRefunded` |
| `POST /admin/bookings/{id}/cancel` | anulare administrativă, `{ "reason": "..." }` (3–300 de caractere) → `CancelResult` |
| `GET /admin/waitlist?q=&facilityId=&from=&to=&page=&pageSize=` | cei care încă așteaptă (`active`, `offered`), în ordinea intervalului și a înscrierii, cu `position` |

- `q` caută în numele titularului și în cod (ex. `USV-0108-12` sau doar `0108`), fără să țină cont de litere mari
  sau diacritice („stefan” găsește „Ștefan”); `%` și `_` sunt text obișnuit, nu tipare. `from` / `to` = ziua
  începerii (ora locală); `to` înaintea lui `from` → `400`.
- O rezervare confirmată care s-a încheiat apare ca `completed` (Finalizată).
- Cota lunară (`Quota`): studenții au `MONTHLY_INCLUDED_BOOKINGS` (implicit 4) rezervări incluse, cadrele didactice
  nelimitat (`priority = true`), publicul extern fără cotă inclusă; se socotesc rezervările neanulate din luna
  rezervării. Aici doar se afișează – impunerea la creare este KAN-33.
- Anularea administrativă: rezervarea trebuie să fie activă și neîncheiată (una în desfășurare se poate anula) →
  altfel `409 BOOKING_NOT_ACTIVE`; regula „cu 2 ore înainte” nu se aplică. Într-o singură tranzacție: rezervarea
  devine `cancelled` (`cancelledBy = administrator`, motivul în `cancelReason`), titularul primește o notificare
  (`cancellation`) cu motivul, cota studenților se restituie, locul se oferă listei de așteptare, iar jurnalul
  primește `booking_cancelled` (autor: administratorul), `quota_refunded` (studenți) și `notification_sent`.

### Utilizatori și suspendarea accesului (KAN-81)

Doar administratori.

| Endpoint | Ce face |
|---|---|
| `GET /admin/users?q=&role=&accessStatus=&page=&pageSize=` | directorul conturilor, ordonat după prenume și nume; fiecare rând are `verification` (ex. „SSO USV · activ”, „E-mail · neconfirmat”), `quotaLabel` (ex. „2 / 4 utilizate”, „Fără limită”) și `quota`; `totals` = toate conturile, studenți, cadre didactice, public extern (nu depind de filtre) |
| `GET /admin/users/export?format=csv` | toți utilizatorii (contractul nu are filtre la export) ca CSV pentru Excel (cel mult 10 000 de rânduri, `Cache-Control: no-store`); `format=xlsx` → 400 |
| `GET /admin/users/{id}` | profilul: datele contului, `accessStatus`, `quota`, `lastLoginAt`; `mobileNumber`, `faculty`, `department`, `campus` sunt `null` (nu există în baza de date) |
| `GET /admin/users/{id}/bookings?page=&pageSize=` | toate rezervările utilizatorului, cele mai recente întâi (o rezervare confirmată încheiată apare `completed`) |
| `PATCH /admin/users/{id}/access` | `{ "status": "suspended" \| "active", "reason": "..." }` (motiv 3–300 de caractere) → `User` |

- `q` caută în nume și e-mail, fără să țină cont de litere mari sau diacritice; `%` și `_` sunt text obișnuit.
  `role` = `student`, `professor`, `external`; `accessStatus` = `active`, `suspended`, `unverified`.
- **Suspendarea** are efect imediat: orice cerere a contului (inclusiv cu un token emis înainte) primește
  `403 ACCOUNT_SUSPENDED`, la fel și autentificarea SSO. Reactivarea deblochează contul imediat. Rezervările
  existente se păstrează; un cont suspendat este sărit la ofertele din lista de așteptare.
- Reguli: conturile de administrator nu se pot suspenda (`409 ADMIN_ACCESS_PROTECTED`); un cont neconfirmat nu
  se poate activa sau suspenda de aici (`409 ACCOUNT_UNVERIFIED` – activarea ar ocoli confirmarea e-mailului);
  aceeași stare din nou → `409 ACCESS_UNCHANGED`. Rolul contului nu se schimbă.
- Jurnalul primește `user_access_changed` („Acces suspendat” / „Acces reactivat”, cu motivul) și
  `user_profile_viewed` („Profil consultat”), ambele cu referința `U-{id}`. Consultarea aceluiași profil de
  către același administrator se înregistrează cel mult o dată la 10 minute.
- La fiecare autentificare reușită se salvează `last_login_at`.

Bază de date existentă: rulează `database/migrations/2026-12-04_user_access.sql` (adaugă `access_status` și
`last_login_at` în `users`; toate conturile existente devin `active`).

### Administrarea facilităților (KAN-82)

Doar administratori. Răspunsul de la creare și editare este `Facility` (aceeași formă ca în `GET /facilities`).

| Endpoint | Ce face |
|---|---|
| `POST /admin/facilities` | adaugă o facilitate (`201`, `Facility`) |
| `PUT /admin/facilities/{id}` | o actualizează (`200`, `Facility`) |
| `DELETE /admin/facilities/{id}` | o dezactivează – „soft delete” (`204`) |

Corpul (`FacilityWrite` din Swagger):

```json
{
  "name": "Teren de tenis",
  "description": "Două terenuri cu zgură",
  "campus": "Campus USV",
  "imageUrl": "https://usv.ro/img/tenis.jpg",
  "sports": ["tennis"],
  "amenities": ["changing_rooms", "floodlights"],
  "openingTime": "09:00",
  "closingTime": "18:00",
  "capacity": 2
}
```

- `name` 2–100 caractere, **unic** fără să conteze literele mari, diacriticele sau spațiile („sala de sport” =
  „Sală de sport”, inclusiv față de o facilitate dezactivată) → altfel `409 FACILITY_NAME_TAKEN`; `sports` cel puțin
  unul, `amenities` opțional (codurile din Swagger; un cod repetat contează o dată); `openingTime` / `closingTime` la
  ore fixe (`HH:00`), închiderea după deschidere; `description` max. 500; `campus` (implicit „Campus USV”);
  `imageUrl` doar `http` / `https`, max. 500. `capacity` (1–50) este o extensie (nu e în Swagger): câte rezervări
  simultane acceptă facilitatea; implicit 1 la creare, iar la `PUT` lipsa ei o păstrează. Câmpurile necunoscute
  (ex. `isActive`, `id`, `type`) și caracterele de control în texte → `400`.
- `type` (intern) se deduce din primul sport: `football` → `football_field`, `fitness` → `gym`, `swimming` →
  `swimming_pool`, celelalte → `sports_hall`.
- `PUT` înlocuiește câmpurile din Swagger: un câmp opțional lipsă se golește (`campus` revine la valoarea
  implicită). Fără nicio schimbare, răspunsul este `200` și nu se scrie nimic în jurnal.
- **Programul** este acum al fiecărei facilități (până acum era 08:00–21:00 pentru toate) și se aplică la rezervări,
  lista de așteptare, calendar, „următorul interval liber”, activitățile USV și orarul zilei. Nu poate fi micșorat
  peste rezervări active sau apariții ale activităților USV care nu s-au încheiat → `409 FACILITY_HOURS_CONFLICT`
  (`extensions`: `affectedBookings`, `affectedActivities`).
- **Capacitatea** nu poate scădea sub cel mai mare număr de rezervări active dintr-un interval →
  `409 FACILITY_CAPACITY_CONFLICT` (`extensions.maxConcurrentBookings`). Când crește, locurile noi se oferă întâi
  celor din lista de așteptare.
- **Dezactivarea**: rândul rămâne în baza de date (`is_active = false`), deci rezervările, activitățile,
  închiderile și jurnalul care îl folosesc rămân în istoric; facilitatea apare `closed` în catalog și în orar, `POST /bookings` o refuză
  (`409 FACILITY_UNDER_MAINTENANCE`), iar lista de așteptare (`409 WAITLIST_NOT_AVAILABLE_FOR_BLOCKED_SLOT`). Dacă are rezervări active care
  nu s-au încheiat (inclusiv una în desfășurare) → `409 FACILITY_HAS_FUTURE_BOOKINGS` (`extensions.futureBookings`):
  acestea se anulează întâi (anulare administrativă sau închidere de mentenanță), ca utilizatorii să fie anunțați.
  Intrările deschise din lista de așteptare se închid (`expired`). A doua oară → `409 FACILITY_ALREADY_INACTIVE`.
  O facilitate dezactivată se poate încă edita.
- Siguranță: verificarea numelui și salvarea rulează sub o blocare PostgreSQL (`pg_advisory_xact_lock`), iar
  facilitatea este blocată (`SELECT … FOR UPDATE`) cât timp se verifică și se modifică – o rezervare simultană
  așteaptă și vede noua stare. Id-ul din cale trebuie să fie un număr între 1 și 2 147 483 647 (altfel `400`).
- Jurnal (în aceeași tranzacție): `facility_created`, `facility_updated` (cu schimbările, ex. „Program: 08:00–21:00 →
  09:00–18:00; Capacitate: 1 → 2”) și `facility_deactivated`, toate cu referința `FAC-{id}`. Cele trei tipuri sunt
  noi față de `AuditEventType` din Swagger.

Bază de date existentă: rulează `database/migrations/2026-12-04_facility_admin.sql` (adaugă descrierea, imaginea,
sporturile, dotările și programul în `facilities`, cu valorile afișate până acum, și cele trei tipuri noi în jurnal).

### Rapoarte și preferințele administratorului (KAN-83)

Doar administratori.

| Endpoint | Ce face |
|---|---|
| `GET /admin/reports/summary?from=YYYY-MM-DD&to=YYYY-MM-DD&facilityId=` | raportul de activitate (`ReportSummary`) |
| `GET /admin/reports/export?from=&to=&facilityId=&format=csv\|xlsx\|pdf` | același raport ca fișier: CSV pentru Excel, registru Excel (XLSX) sau document PDF (A4) (`Cache-Control: no-store`) |
| `GET /admin/me/preferences` | preferințele administratorului autentificat (`AdminPreferences`) |
| `PUT /admin/me/preferences` | le salvează (`AdminPreferences`) |

- Raportul conține **doar numere agregate**, fără nume sau alte date personale. O rezervare intră în perioadă după
  ziua în care începe (ora locală, capetele incluse): `upcomingConfirmed` = active neîncheiate (și cele în
  desfășurare), `completed` = încheiate, `cancelled` = anulate, iar `registered` = suma lor. `byFacility` are câte un
  rând pentru fiecare facilitate activă (cele dezactivate doar dacă au rezervări în perioadă). `maintenance` =
  închiderile care încep în perioadă, cu rezervările anulate, cotele restituite și utilizatorii anunțați la
  confirmarea lor.
- `from` și `to` sunt obligatorii; `to` înaintea lui `from` sau mai mult de 366 de zile → `400`; `facilityId`
  inexistent → `404`. La export, `format` este obligatoriu (`csv`, `xlsx` sau `pdf`; altceva → `400`).
- XLSX (openpyxl): foaia „Raport”, cu numere reale în celule; textele care încep cu `=`, `+`, `-`, `@` primesc `'` în
  față (nu devin formule). PDF (fpdf2): indicatorii, tabelul pe facilități și mentenanța, cu fontul DejaVu Sans din
  `app/assets/fonts` (are diacriticele ă, â, î, ș, ț; licența în `LICENSE.txt` din același folder).
  După `git pull` rulează `pip install -r requirements-dev.txt` (au apărut `openpyxl` și `fpdf2`).
- Preferințele: `emailIncidentsAndCancellations`, `inAppNotifications`, `dailyActivityReport` (implicit `true`,
  `true`, `false` până la prima salvare). `PUT` cere toate trei, doar `true` / `false`; câmpurile necunoscute → `400`.
  Fiecare administrator vede și schimbă doar preferințele lui (id-ul vine din token). O schimbare se scrie în jurnal
  (`preferences_updated`, referința `U-{id}`); aceleași valori nu se mai scriu. Deocamdată preferințele doar se
  păstrează: trimiterea alertelor pe e-mail și a raportului zilnic ține de livrarea notificărilor (Epic 8).

Bază de date existentă: rulează `database/migrations/2026-12-04_reports_preferences.sql` (tabela
`admin_preferences` și tipul `preferences_updated` în jurnal), după `2026-12-04_facility_admin.sql`.

### Gradul de ocupare pe facilități și intervale (KAN-112)

Doar administratori. `GET /admin/reports/occupancy?from=YYYY-MM-DD&to=YYYY-MM-DD&facilityId=` (perioada în zile
întregi, cel mult 92; `facilityId` opțional):

- Unitatea este **ora-loc**: o oră din programul facilității, pentru un loc (bazinul cu capacitatea 4 are 4 ore-loc
  în fiecare oră). Pentru fiecare facilitate: `places` (ore-loc din program), `blocked` (ore blocate de activități
  USV sau mentenanță), `available`, `booked` (rezervări neanulate – active sau încheiate – cel mult cât capacitatea),
  `free` și `rate` = rezervate / disponibile, în procente cu o zecimală (`null` dacă nu e nimic disponibil). O
  rezervare rămasă într-o oră blocată nu se numără. O rezervare de mai multe ore se numără în fiecare oră.
- Defalcări: `days` (fiecare zi), `byWeekday` (luni … duminică), `byHour` (08:00 … 20:00), `heatmap` (harta
  „zi a săptămânii × oră”, pentru orele aglomerate și cele goale) și `busiest` / `quietest` (primele 3 celule din
  hartă, dintre cele cu ore disponibile). `overall` adună toate facilitățile din raport.
- Doar date agregate, fără informații despre utilizatori. `to` înaintea lui `from` sau peste 92 de zile → 400;
  facilitate inexistentă → 404.

### Raportul lunar pe e-mail (KAN-113)

Bază de date existentă: `alembic upgrade head` (migrarea `0004`, tabela `monthly_report_emails`).

- **În prima zi a fiecărei luni**, procesul din fundal trimite **fiecărui administrator activ** raportul de
  activitate al lunii trecute: rezumatul în e-mail (rezervări, închideri de mentenanță, încasări) și raportul
  complet ca **PDF atașat** (același ca la `GET /admin/reports/export?format=pdf`). Nu trebuie ales nimic: îl
  primesc toți administratorii activi (cei suspendați, nu).
- **O singură dată pe lună** pentru fiecare administrator: fiecare trimitere are un rând în
  `monthly_report_emails` (unic pe lună + administrator), deci repornirile sau mai multe procese nu dublează
  e-mailul. Dacă aplicația a fost oprită pe 1, raportul pleacă în primele 3 zile ale lunii, la pornire.
- **Erori**: dacă serverul de e-mail nu răspunde, se reîncearcă automat (după 1, 5, 15, 60 de minute), până la
  `NOTIFICATION_MAX_ATTEMPTS` (implicit 5); apoi trimiterea devine `failed`, cu motivul în `lastError`.
- Cu `EMAIL_MODE=simulated` (implicit) nu pleacă nimic; cu `EMAIL_MODE=smtp` (ex. Mailpit) e-mailul apare la
  http://localhost:8025, cu PDF-ul atașat.
- `GET /admin/reports/monthly` – istoricul trimiterilor (luna, administratorul, `status`, încercări, eroarea).
- `POST /admin/reports/monthly/send-now?month=YYYY-MM` – trimite **acum** raportul (implicit luna trecută) doar
  administratorului curent, pentru verificare; trimiterile programate nu se schimbă. Răspuns: `sentTo`,
  `delivered` (`false` în modul simulat). Server de e-mail indisponibil → 503 `EMAIL_NOT_SENT`.

### Livrarea notificărilor și reîncercarea (KAN-84)

Doar administratori.

| Endpoint | Ce face |
|---|---|
| `GET /admin/notification-deliveries?status=&channel=&date=YYYY-MM-DD&page=&pageSize=` | livrările alertelor (`NotificationDelivery`), cu `pendingRetryCount` |
| `GET /admin/notification-deliveries/{id}` | detaliile unei livrări |
| `POST /admin/notification-deliveries/{id}/retry` | „Reîncearcă acum”: o încercare imediată (`202`, livrarea actualizată) |

- La o blocare (și la redeschiderea anticipată), fiecare notificare din aplicație primește câte o livrare pentru
  fiecare canal extern ales în `notifyChannels` (`sms`, `email`, `push`; `in_app` este notificarea însăși). Livrările
  se pun în coadă (`queued`) în aceeași tranzacție cu blocarea: dacă blocarea eșuează, nu pleacă nicio alertă.
  Referința este codul rezervării anulate (`USV-…`) sau al intervenției (`INC-…`).
- Un proces din fundal (pornit odată cu aplicația) trimite la fiecare 15 secunde livrările scadente. La eșec,
  livrarea trece în `retrying`, cu `lastError` și `nextAttemptAt` peste 1, 5, 15, apoi 60 de minute; după 5 încercări
  devine `failed` și apare în jurnal (`notification_failed`). Mai multe procese pot rula simultan
  (`FOR UPDATE SKIP LOCKED`): o livrare nu se trimite de două ori.
- `retry` înregistrează încercarea în jurnal (`notification_retried`, cu administratorul și rezultatul). O livrare deja
  trimisă (`sent` / `delivered`) → `409 ALREADY_DELIVERED`; două apăsări simultane trimit o singură dată. O livrare
  `failed` reîncercată fără succes rămâne `failed` (nu reintră singură în coadă). Retrimiterea nu schimbă nimic
  altceva: blocarea, anulările și cotele restituite rămân cum au fost aplicate.
- Lista arată întâi livrările care nu au ajuns la destinatar (`queued`, `retrying`, `failed`), apoi cele mai noi;
  `pendingRetryCount` le numără indiferent de filtre. `date` = ziua creării (ora locală).
- SMS și push sunt simulate (`app/services/notification_senders.py`) și reușesc; e-mailul se trimite real prin
  SMTP când `EMAIL_MODE=smtp` (vezi KAN-49 mai jos), altfel este și el simulat. Pentru o demonstrație a cozii, pune în `.env`
  `NOTIFICATION_SIMULATED_FAILURES=["email"]`: livrările pe e-mail eșuează până scoți setarea. Alte setări:
  `NOTIFICATION_MAX_ATTEMPTS` (implicit 5), `NOTIFICATION_WORKER_ENABLED` (implicit `true`; în teste `false`),
  `NOTIFICATION_WORKER_INTERVAL_SECONDS` (implicit 15).

Bază de date existentă: rulează `database/migrations/2026-12-10_notification_deliveries.sql` (tabela
`notification_deliveries` și tipul `delivery_status`), după `2026-12-04_reports_preferences.sql`.

### Eliberarea anticipată (KAN-40)

`POST /bookings/{id}/release-early` cu `{"releaseFrom": "2030-01-07T09:30:00+02:00"}` – „Pleci la 18:30? Anunță
eliberarea anticipată.”

- Doar pentru o rezervare activă, plătită (sau gratuită) și **în desfășurare**; titularul sau un administrator.
- `releaseFrom` este între acum și sfârșitul rezervării (secundele se ignoră); altfel `422 INVALID_TIME_RANGE`. Înainte
  de început sau după sfârșit → `422 BOOKING_NOT_IN_PROGRESS`; anulată → `409 BOOKING_NOT_ACTIVE`; eliberată deja →
  `409 BOOKING_ALREADY_RELEASED`; neplătită → `409 BOOKING_NOT_PAID`.
- Rezervarea **nu** se anulează și **nu** se rambursează: rămâne în istoric (finalizată la sfârșitul intervalului), cu
  `earlyReleasedAt`; `canReleaseEarly` arată dacă se poate elibera acum.
- Cei care au rezervare la aceeași facilitate imediat după (ex. 10:00 după o rezervare 09:00–10:00) primesc notificarea
  „Poți începe antrenamentul mai devreme.” Nu se creează nicio rezervare peste cea existentă (intervalele au 60 de
  minute, deci restul de oră nu se poate rezerva separat). Intrare în jurnal: `booking_released_early`.

Bază de date existentă: rulează `database/migrations/2026-12-10_release_early.sql` (tipul nou din jurnal).

### E-mailuri la confirmare, anulare și reminder (KAN-49)

Fiecare anunț este o notificare în aplicație plus o livrare pe e-mail, pusă în coada KAN-84 în aceeași tranzacție cu
acțiunea. E-mailul pleacă după commit, din procesul din fundal (cu reîncercări), deci o rezervare nu eșuează
niciodată din cauza serverului de e-mail. Toate apar în „Jurnal și notificări” (`/admin/notification-deliveries`).

| Când | Notificarea (`category`) |
|---|---|
| rezervare gratuită creată, rezervare acceptată din lista de așteptare | `booking_confirmation` – „Rezervarea USV-… este confirmată” |
| rezervare cu preț, după plată | `payment_receipt` (chitanța ține loc de confirmare; nu se trimite confirmare cât timp e neplătită) |
| mutare acceptată din lista de așteptare | `booking_confirmation` – „Rezervarea ta a fost mutată”, cu intervalul vechi |
| anulare de către titular (sau de un administrator din `/bookings/{id}/cancel`) | `cancellation` – cu motivul și rambursarea, dacă există |
| anulare din `/admin/bookings/{id}/cancel` | `cancellation` existentă, acum și pe e-mail |
| cu 2 ore înainte de început | `reminder` – „Reminder: {facilitate} la HH:MM” |

- Reminderul îl pune procesul din fundal, o singură dată pe rezervare (`bookings.reminder_sent_at`; `SKIP LOCKED`,
  deci două procese nu-l trimit de două ori). Nu primesc reminder: rezervările neplătite, anulate, eliberate anticipat,
  deja începute și cele făcute chiar în fereastra de 2 ore (au primit confirmarea cu aceleași detalii). Mutarea
  rezervării (`PATCH`) golește `reminder_sent_at`, ca noul interval să aibă reminderul lui.
- Job-ul reminderelor (KAN-51) este un pas al fiecărei runde a procesului din fundal (implicit la 15 secunde):
  reminderul se creează și pleacă pe e-mail în aceeași rundă, deci cel mult 15 secunde după momentul stabilit
  (`REMINDER_LEAD_MINUTES` înainte de început). Dacă aplicația a fost oprită la momentul stabilit, reminderul pleacă
  la prima rundă după pornire, cât timp rezervarea nu a început. Pașii rundei (plăți expirate, remindere, livrări)
  sunt independenți: o eroare într-unul nu le oprește pe celelalte, iar o rezervare cu o problemă este reîncercată
  la runda următoare fără să blocheze reminderele altora (`tests/test_reminders.py`).
- E-mailul are text simplu și HTML (subiect „USV Sport · {titlu}”, salutul, textul notificării, butonul „Vezi
  rezervările tale” spre `{FRONTEND_URL}/programari`). Tot textul din baza de date este escapat în HTML, iar
  subiectul nu poate conține rânduri noi (fără antete străine, ex. `Bcc`).
- Erorile serverului devin `lastError` scurte, fără adresa serverului sau cont: „Serverul de e-mail nu a putut fi
  contactat.”, „… a refuzat autentificarea (verifică contul SMTP).”, „… a refuzat adresa destinatarului.”, „… a
  respins mesajul (cod NNN).”; livrarea intră în coada de reîncercare.

**Configurare** (în `.env`; parola SMTP stă doar acolo):

| Setare | Implicit | Ce face |
|---|---|---|
| `EMAIL_MODE` | `simulated` | `smtp` = trimitere reală; `simulated` = nu pleacă nimic (în teste mereu `simulated`) |
| `SMTP_HOST` / `SMTP_PORT` | `localhost` / `1025` | serverul SMTP (valorile Mailpit) |
| `SMTP_SECURITY` | `none` | `none` (doar server local), `starttls` (de obicei 587), `ssl` (de obicei 465); certificatul este verificat |
| `SMTP_USERNAME` / `SMTP_PASSWORD` | gol | contul serverului; gol = fără autentificare |
| `SMTP_TIMEOUT_SECONDS` | `10` | cât se așteaptă serverul |
| `EMAIL_FROM` | `USV Sport <no-reply@usv-sport.local>` | expeditorul |
| `FRONTEND_URL` | `http://localhost:5173` | adresa aplicației, pentru linkul din e-mail |
| `REMINDER_LEAD_MINUTES` | `120` | cu cât înainte pleacă reminderul |

**Testare locală cu Mailpit** (prinde toate e-mailurile, fără cont): descarcă `mailpit-windows-amd64.zip` de la
<https://github.com/axllent/mailpit/releases>, dezarhivează și pornește `mailpit.exe` (SMTP pe portul 1025, interfața
la <http://localhost:8025>). În `.env` pune `EMAIL_MODE=smtp`, repornește serverul, fă o rezervare: în maximum 15
secunde e-mailul apare în Mailpit.

Bază de date existentă: rulează `database/migrations/2026-12-10_booking_emails.sql` (coloana
`bookings.reminder_sent_at` și indexul ei).

### Centrul de notificări (KAN-50)

Utilizatorul își vede notificările din aplicație (confirmări, remindere, anulări, oferte din lista de așteptare,
activități USV, mentenanță, incidente, plăți) și le marchează ca citite. Toate endpoint-urile cer autentificare și
lucrează doar cu notificările utilizatorului curent: o notificare a altcuiva primește același `404
NOTIFICATION_NOT_FOUND` ca una inexistentă.

| Metodă | Cale | Ce face |
|---|---|---|
| GET | `/notifications?tab=&read=&category=&page=&pageSize=` | notificările, cele mai noi primele, cu `unreadCount` (totalul necititelor, indiferent de filtre) |
| GET | `/notifications/unread-count` | `{"unreadCount": 3}`, pentru insigna din meniu |
| POST | `/notifications/read-all` | marchează toate ca citite (`204`) |
| GET | `/notifications/{id}` | o notificare (nu o marchează ca citită) |
| PATCH | `/notifications/{id}` | `{"read": true}` = citită, `{"read": false}` = din nou necitită |

- Taburile: `all` (implicit), `unread`, `bookings` (confirmare, reminder, anulare, plăți), `waitlist` (oferte),
  `campus_incidents` (activități USV, mentenanță, incidente, redeschideri). Tabul, `read` și `category` se combină;
  o combinație imposibilă întoarce o listă goală.
- Fiecare notificare are `priority` (`urgent` doar pentru incidentele urgente), `read` / `readAt`, `deliveredVia`
  (`in_app` plus canalele externe pe care a fost trimisă cu succes, ex. `email`) și `related` (rezervarea,
  facilitatea, intrarea din lista de așteptare, incidentul).
- `action`: pentru o ofertă din lista de așteptare încă deschisă – `accept_waitlist_offer` („Solicită mutarea la
  HH:MM” / „Rezervă intervalul de la HH:MM”, `href` = `/waitlist/{id}/accept`), împreună cu `offer` (intervalul
  actual, cel oferit, `replacesNotAdds`, `offerExpiresAt`); pentru o rezervare confirmată care nu s-a încheiat –
  `open_booking` („Vezi rezervarea”, `href` = `/bookings/{id}`); altfel `null`.
- O notificare deja citită își păstrează momentul primei citiri; `read-all` atinge doar notificările utilizatorului.

Bază de date existentă: rulează `database/migrations/2026-12-11_notifications_unread.sql` (indexul notificărilor
necitite, pentru contorul din meniu).

### Preferințele de notificare (KAN-52)

`GET /users/me/notification-preferences` întoarce comutatoarele pe canale și matricea „Categorie × Canal”;
`PUT` cu aceeași formă (ambele părți opționale) salvează doar ce s-a trimis. Fără preferințe salvate, e-mailul e
pornit pentru toate categoriile.

```json
{ "channels": { "email": { "enabled": false } },
  "categories": [ { "category": "reminder", "channels": ["in_app"] } ] }
```

- **E-mailul** se poate opri general sau pe categorii. Preferința se aplică la punerea în coadă
  (`NotificationDeliveryService.enqueue`), deci pentru orice notificare: confirmări, remindere, anulări, plăți,
  incidente.
- **Urgențele nu dispar:** `incident_urgent` păstrează mereu e-mailul (o cerere care îl scoate primește
  `422 URGENT_CHANNEL_REQUIRED`), iar urgențele pleacă pe e-mail chiar și cu e-mailul oprit general.
- **În aplicație** nu se poate opri (`422 IN_APP_REQUIRED`): centrul de notificări păstrează istoricul.
- **Push și SMS** nu sunt disponibile (nu există dispozitive sau numere de telefon salvate): apar oprite, iar
  pornirea lor primește `422 CHANNEL_UNAVAILABLE` (cu `extensions.channel`).
- O cerere respinsă nu salvează nimic; categoriile netrimise rămân neschimbate.

Bază de date existentă: rulează `database/migrations/2026-12-11_notification_preferences.sql` (tabela
`notification_preferences`).

### Regula anti-suprapunere în baza de date (KAN-14)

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

Bază de date existentă: rulează `database/migrations/2026-12-11_booking_capacity.sql`. Fișierul conține la final
și o interogare (comentată) care arată rezervările existente care depășesc deja capacitatea.

### Loguri și monitorizarea erorilor (KAN-92)

- **Loguri JSON**: fiecare rând este un obiect JSON (`timestamp` în UTC, `level`, `logger`, `message`), ușor de
  căutat și de filtrat. Pentru rânduri lizibile în PyCharm pune `LOG_FORMAT=text` în `.env`. Nivelul: `LOG_LEVEL`.
- **Identificatorul cererii**: fiecare răspuns are antetul `X-Request-ID` (păstrat dacă vine de la client / proxy
  cu formă validă, altfel generat). Toate rândurile de log scrise în timpul cererii au `requestId`, `userId` și
  `userRole`. La final se scrie rândul `request`: metodă, cale (**fără** query string), status, `durationMs`.
  Logul de acces al uvicorn este oprit (avea query string-ul).
- **Erori neprevăzute (bug-uri)**: răspunsul este `500` RFC 7807 cu `code: INTERNAL_ERROR` și
  `extensions.requestId`, fără detalii interne. În log apare eroarea cu stack trace-ul, cererea și utilizatorul.
  Frontend-ul poate citi `X-Request-ID` (este în `Access-Control-Expose-Headers`), ca utilizatorul să-l dea echipei.
- **Monitorizare (Sentry)**: pornită doar dacă `SENTRY_DSN` este în `.env` (cont gratuit pe sentry.io, proiect
  Python, se copiază DSN-ul). O eroare 500 apare acolo cu tipul și mesajul erorii, stack trace-ul, metoda și calea,
  `request_id` și utilizatorul afectat **doar prin id și rol**. Erorile normale (400, 401, 403, 404, 409, 422) nu
  se trimit.
- **Fără date sensibile**: logurile și Sentry nu primesc antete (deci nici token-ul), cookie-uri, corpul cererilor,
  query string-uri, adrese IP, e-mailuri sau nume. Textele de eroare trec printr-un filtru (`app/core/logs.py`,
  `scrub`) care ascunde e-mailurile, token-urile JWT / Bearer, parolele și valorile SQL din mesajele SQLAlchemy și
  PostgreSQL. Evenimentul Sentry este reconstruit dintr-o listă de câmpuri permise, fără variabilele locale.
- Fișiere: `app/core/logs.py`, `app/core/request_context.py`, `app/core/request_middleware.py`,
  `app/core/monitoring.py`; teste: `tests/test_logging.py` (Sentry primește acolo un transport de test, fără rețea).

### Evaluarea facilității după rezervare (KAN-108)

- `PUT /bookings/{id}/rating` – `{ "score": 1–5, "comment": "..." }` (comentariul opțional, cel mult 500 de
  caractere; textul gol = fără comentariu). Creează evaluarea (**201**) sau o modifică (**200**): cel mult una per
  rezervare. Doar **titularul** (altcineva, inclusiv administratorul → 403), doar după **ora de sfârșit** (409
  `BOOKING_NOT_FINISHED`, cu `extensions.endTime`) și doar pentru o rezervare **neanulată** (409
  `BOOKING_CANCELLED`). Notă sau comentariu greșit → 400 `VALIDATION_ERROR`.
- `GET /bookings/{id}/rating` – evaluarea mea (fără evaluare → 404 `RATING_NOT_FOUND`);
  `DELETE /bookings/{id}/rating` – o retrage (204).
- **Media facilității**: fiecare facilitate din catalog (`GET /facilities`, și în administrare) are
  `rating: { "average": 4.3, "count": 12 }` (`average` cu o zecimală, `null` fără evaluări), calculată la fiecare
  cerere, deci se actualizează imediat după o evaluare nouă, modificată sau retrasă.
- `GET /facilities/{id}/ratings?page=&pageSize=` – media și evaluările facilității (nota, comentariul, data), cele
  mai noi primele, **fără numele autorilor**. Pentru orice utilizator autentificat.

### Sesizări de la utilizatori (KAN-109)

Bază de date existentă: `alembic upgrade head` (migrarea `0003`: categoria de notificare `report_update` și tipul
`report_status_changed` din jurnal).

**Utilizatorul** (`/facility-reports`; fiecare vede doar sesizările lui, a altcuiva → 404):

- `POST /facility-reports` – `{ "facilityId": 1, "bookingId": 12, "description": "Plasa porții este ruptă." }`
  (`bookingId` opțional: rezervarea ta, la aceeași facilitate, altfel 422 `INVALID_BOOKING`; descrierea 10–1000 de
  caractere). Cel mult **10 sesizări în 24 de ore** per utilizator (429 `REPORT_LIMIT_REACHED`). Răspuns 201, cu
  `code` (ex. `SES-12`) și `status: new`.
- `GET /facility-reports?status=` și `GET /facility-reports/{id}` – sesizările mele (cu răspunsul
  administratorului, `adminNote`).
- `PUT /facility-reports/{id}/photo` – corpul cererii este **imaginea** (`Content-Type` `image/jpeg`, `image/png`
  sau `image/webp`), cel mult 2 MB (413 `PHOTO_TOO_LARGE`, citirea se oprește la 2 MB). Conținutul este verificat
  după primii octeți: alt tip decât cel declarat, SVG, GIF sau orice altceva → 422 `INVALID_PHOTO`. Doar cât timp
  sesizarea este nouă (409 `REPORT_NOT_EDITABLE`).
- `GET /facility-reports/{id}/photo` – pentru autor și administratori, cu `nosniff` și
  `Content-Security-Policy: sandbox` (o imagine deschisă direct nu poate rula nimic).

**Administratorul** (`/admin/facility-reports`):

- `GET /admin/facility-reports?status=&facilityId=` – toate sesizările, cele mai noi primele, cu autorul (nume,
  e-mail, rol) și `totals` (câte sunt `new` / `inProgress` / `resolved`, pentru file).
- `PATCH /admin/facility-reports/{id}` – `{ "status": "in_progress" | "resolved", "adminNote": "..." }`. Stări:
  nouă → în lucru / rezolvată; în lucru → rezolvată; rezolvată → în lucru (redeschidere); altfel 409
  `INVALID_STATUS_TRANSITION` (aceeași stare fără răspuns nou → 409 `REPORT_STATUS_UNCHANGED`). La rezolvare se
  salvează cine și când (`resolvedBy`, `resolvedAt`); la redeschidere se șterg.
- **Autorul este anunțat** la fiecare stare nouă: notificare în aplicație (categoria `report_update`, în fila
  „Campus și incidente”) și e-mail, cu răspunsul administratorului. Un răspuns fără schimbare de stare nu trimite
  notificare. Fiecare modificare apare în jurnalul de acțiuni („Sesizare actualizată”, ex. „Nouă → Rezolvată”).

### Tabelele pentru evaluări și sesizări (KAN-107)

Migrarea Alembic `0002` (și `schema.sql`). Endpoint-urile vin în KAN-108 (evaluări) și KAN-109 (sesizări).
Bază de date existentă: `alembic upgrade head`.

- **`facility_ratings`** – evaluarea unei rezervări: `score` (1–5) și `comment` (opțional, cel mult 500 de
  caractere). **Cel mult o evaluare per rezervare** (`uq_ratings_booking`). Utilizatorul și facilitatea se iau din
  rezervare, deci nu pot ajunge să nu se potrivească. Ștergerea rezervării șterge și evaluarea.
- **`facility_reports`** – sesizările („plasă ruptă”): utilizatorul, facilitatea, rezervarea (opțional),
  `description` (10–1000 de caractere), `status` (`new` → `in_progress` → `resolved`, tipul `report_status`),
  fotografia opțională (`photo` + `photo_content_type`: JPEG, PNG sau WebP, cel mult 2 MB), răspunsul
  administratorului (`admin_note`), cine și când a rezolvat-o. `resolved_at` există doar la `resolved`.
  Indexuri pentru lista administratorului (după stare și dată) și „sesizările mele”.
- Constrângerile sunt în baza de date, deci nicio scriere (nici din pgAdmin) nu le poate ocoli. Fotografia nu se
  încarcă odată cu listele (se citește doar la cerere). Teste: `tests/test_feedback_tables.py`.

### Docker Compose (KAN-89)

Tot proiectul pornește cu o singură comandă, fără Python, Node sau PostgreSQL instalate (doar
[Docker Desktop](https://www.docker.com/products/docker-desktop/)). Din folderul backend-ului:

```
docker compose up --build
```

| Serviciu | Adresă | Ce este |
|---|---|---|
| `frontend` | http://localhost:5173 | aplicația React, construită și servită de nginx |
| `backend` | http://localhost:8000/docs | API-ul (Swagger UI) |
| `mailpit` | http://localhost:8025 | e-mailurile trimise de aplicație (nu pleacă nimic în afară) |
| `db` | `localhost:5434` | PostgreSQL 16 (pgAdmin: utilizator `postgres`, baza `db_campus_sports`) |

- **Prima pornire**: backend-ul așteaptă baza, rulează `alembic upgrade head` (creează schema), apoi
  `database/seed.sql` (datele de test). La repornire aplică doar migrările noi; seed-ul rulează **doar**
  dacă nu există niciun utilizator, deci datele nu se dublează și nu se șterg (`docker/start.py`).
- **Setări**: compose citește fișierul `.env` din folderul backend-ului (același ca la rularea din PyCharm).
  Obligatoriu: `JWT_SECRET` (fără el pornirea se oprește cu un mesaj). Opțional: `DOCKER_DB_PASSWORD`
  (parola bazei din container), `FRONTEND_DIR` (dacă frontend-ul nu este în `../../Frontend/Frontend`),
  `FRONTEND_USE_MOCK_API` (`true` implicit: frontend-ul folosește datele lui simulate cât timp autentificarea
  nu este legată de backend). `.env` nu intră în imagini (`.dockerignore`).
- **Securitate**: toate porturile sunt deschise doar pe calculatorul tău (`127.0.0.1`); backend-ul rulează
  în container cu un utilizator obișnuit, nu cu root; e-mailurile merg doar în Mailpit.
- **Baza din container este separată** de cea din pgAdmin-ul tău (portul 5434, nu 5432 / 5433).
- Comenzi utile: `docker compose down` (oprește), `docker compose down -v` (oprește și **șterge datele**
  bazei din container; la următoarea pornire se reîncarcă seed-ul), `docker compose logs -f backend`.
- Fișiere: `Dockerfile` și `.dockerignore` (backend), `docker-compose.yml`, `docker/start.py`; în proiectul de
  frontend: `Dockerfile`, `nginx.conf`, `.dockerignore`.

### Migrări Alembic (KAN-15, KAN-88)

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
  valorile noi pentru notificările și jurnalul sesizărilor (KAN-109); `0004` – trimiterile raportului lunar (KAN-113).
- **O schimbare nouă de schemă**: `alembic revision -m "descriere" --rev-id 0005` creează fișierul migrării;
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

### Plata rezervărilor (utilizatori)

| Metodă | Cale | Descriere |
|---|---|---|
| GET | `/bookings/price-quote?facilityId=&startTime=` | prețul unei rezervări pentru utilizatorul curent (`PriceQuote`) |
| POST | `/bookings` | acceptă `expectedPrice`; prețul > 0 → rezervare `pending_payment` cu `payment` și `paymentDueAt` |
| GET | `/payments?status=&page=&pageSize=` | plățile mele |
| GET | `/payments/{id}` | detaliile plății mele |
| POST | `/payments/{id}/confirm` | plata cu `{"paymentMethodToken": "tok_visa"}` (antet opțional `Idempotency-Key`) |
| GET | `/payments/{id}/receipt` | chitanța PDF (doar plăți încasate) |
| GET | `/users/me/quota?month=YYYY-MM` | rezervările lunii la preț redus (`Quota`, cu `nextPriceTier`) |

- **Prețul**: studenții și cadrele didactice plătesc prețul redus al facilității pentru primele 4 rezervări care încep
  într-o lună (se numără și cele în așteptarea plății; cele anulate nu), apoi prețul întreg; publicul extern (și
  administratorii) plătesc mereu prețul întreg. Rezervarea nu mai este refuzată după 4. Tariful și prețul se fixează la
  creare (`bookings.price_tier`, `bookings.price`). Două rezervări simultane ale aceleiași persoane nu pot lua amândouă
  ultima rezervare la preț redus (utilizatorul este blocat la calcul). `expectedPrice` diferit de prețul de acum →
  `409 PRICE_CHANGED`.
- **Plata**: prețul > 0 lei creează o plată `pending`, iar rezervarea ține intervalul 15 minute
  (`PAYMENT_TIMEOUT_MINUTES`). În baza de date rezervarea este `confirmed` (ocupă locul ca orice rezervare activă); în
  API apare `pending_payment` până la plată. Un preț de 0 lei confirmă direct rezervarea, fără plată.
- **Procesatorul de plăți este simulat** (`app/services/payment_processor.py`): datele cardului nu ajung la server,
  doar un token. Tokenuri de test: `tok_visa`, `tok_mastercard` (reușesc), `tok_declined`, `tok_insufficient_funds`,
  `tok_expired_card` (refuzate); orice alt token este refuzat ca metodă invalidă. Card refuzat → `402 PAYMENT_DECLINED`
  (`extensions`: `reason`, `expiresAt`, `attemptsLeft`), se poate încerca din nou până la expirare; după 5 încercări →
  `429 PAYMENT_ATTEMPTS_EXCEEDED` (`PAYMENT_MAX_ATTEMPTS`). Plătită deja → `409 PAYMENT_ALREADY_COMPLETED`, sau
  plata însăși dacă `Idempotency-Key` este cel al plății reușite. Două confirmări simultane încasează o singură dată.
- La plată: chitanța `CH-AAAA-NNNNNN`, notificare (în aplicație și pe e-mail), jurnal (`payment_succeeded`,
  `payment_failed`).
- **Expirarea**: procesul din fundal anulează la fiecare rundă rezervările neplătite la timp (`cancelledBy=system`,
  plata `expired`), anunță titularul și oferă intervalul listei de așteptare. O plată după termen →
  `409 PAYMENT_EXPIRED`.
- **Anularea de către titular**: o rezervare neplătită se poate anula oricând (plata devine `cancelled`); una plătită
  cu cel puțin 2 ore înainte, cu rambursare integrală (`refund` în răspuns, `initiatedBy=user`). `quotaRestored` arată
  dacă s-a restituit o rezervare la preț redus.
- **Lista de așteptare**: acceptarea unei oferte creează o rezervare cu preț, ca `POST /bookings`; o mutare
  (`replaceBookingId`) păstrează tariful, prețul și plata rezervării vechi (diferența de preț între facilități nu se
  calculează încă).
- Fiecare utilizator vede doar plățile lui (altfel 404); răspunsurile au `Cache-Control: no-store`.

Bază de date existentă: rulează `database/migrations/2026-12-10_user_payments.sql` (tariful și prețul pe rezervări,
`payments.idempotency_key`), după `2026-12-10_payments.sql`. Rezervările existente primesc tariful după vechea regulă
(studenți `reduced`, ceilalți `full`).

### Plăți – administrare

Doar administratori. Plățile conțin date personale: răspunsurile și exporturile au `Cache-Control: no-store`.

| Endpoint | Ce face |
|---|---|
| `GET /admin/payments?status=&q=&facilityId=&userId=&from=&to=&page=&pageSize=` | plățile (`Payment`), cele mai noi primele, cu `totals` (încasat, rambursat, net) |
| `GET /admin/payments/export?from=&to=&format=csv\|xlsx\|pdf&status=&facilityId=` | plățile ca fișier, cu totalurile (perioada obligatorie, cel mult 366 de zile) |
| `GET /admin/payments/{id}` | plata, cu rambursările și istoricul rezervării din jurnal |
| `POST /admin/payments/{id}/refund` | rambursare manuală integrală, cu `reason` (3–300 de caractere), fără anularea rezervării |

- `q` caută în numele persoanei, codul rezervării (`USV-…`) și numărul chitanței (`CH-…`); `from` / `to` = ziua
  creării plății. Rambursarea manuală merge doar pentru o plată `succeeded` (altfel `409 PAYMENT_NOT_REFUNDABLE`);
  două cereri simultane rambursează o singură dată. Se scrie în jurnal (`payment_refunded`), iar titularul primește o
  notificare în aplicație și pe e-mail.
- **Rambursări automate**: anularea administrativă (`POST /admin/bookings/{id}/cancel`), o închidere de mentenanță
  și o activitate USV cu `resolveConflicts=true` rambursează integral plata rezervărilor anulate, în aceeași
  tranzacție (răspunsul anulării are `refund`; notificarea spune suma rambursată). O plată neîncasată (`pending`,
  `failed`) se anulează. Previzualizările blocării și ale activității au `paymentsToRefund` și `refundTotal`.
- **Prețurile facilităților**: `fullPrice` și `reducedPrice` (lei / 60 de minute, 0–10 000, cel mult 2 zecimale) sunt
  obligatorii la `POST` / `PUT /admin/facilities`; redus mai mare decât întreg → `400 INVALID_PRICING`. Schimbarea
  prețurilor apare în jurnal. Catalogul arată `pricing` pentru fiecare facilitate.
- `GET /admin/bookings` are filtrul `paymentStatus`; rezervările din administrare au `priceTier`, `price` și `payment`.
- Raportul (`/admin/reports/summary` și exporturile lui) are `revenue`: încasat (după data plății), rambursat (după
  data rambursării), net și câte plăți la preț redus / întreg; fiecare facilitate are `revenue` (net).
- Procesatorul de plăți este simulat: o rambursare reușește imediat.

Bază de date existentă: rulează `database/migrations/2026-12-10_payments.sql` (prețurile facilităților, tabelele
`payments` și `refunds`, tipurile noi), după `2026-12-10_notification_deliveries.sql`. Pentru date de încercare
rulează apoi `database/demo_payments.sql` (4 rezervări pentru mâine cu plăți: plătite, rambursată, în așteptare).

Prețurile actuale (lei / 60 de minute, întreg / redus): Teren 250 / 125, Bazin 60 / 30, Sală de sport 250 / 125,
Sală fitness 250 / 125. Sunt în `seed.sql` pentru o bază nouă. Bază de date existentă: rulează
`database/migrations/2026-12-11_facility_prices.sql` (după `2026-12-10_payments.sql`); la final afișează
prețurile, ca să le verifici. Prețurile noi se aplică doar rezervărilor făcute de acum înainte.

### Orarul universitar al zilei (KAN-79)

Doar administratori. `GET /admin/schedule?date=YYYY-MM-DD&facilityId=` (`date` obligatoriu) – doar citire:

- `entries`: rândurile tabelului „Orarul universitar”, din `blocked_slots`, tăiate la programul fiecărei facilități,
  în ordinea orei: aparițiile activităților USV (`course` / `event`, cu `activityId`, sursa „Curs universitar ·
  organizator”) și închiderile de mentenanță (`repair` pentru reparații și defecțiuni, altfel `maintenance`, cu
  `incidentId`, sursa „Incident INC-…”). O închidere de mai multe zile apare în fiecare zi; una redeschisă anticipat
  apare scurtată (sau deloc, dacă a fost ridicată de la început). `facilityId` restrânge doar tabelul (facilitate
  inexistentă → `404`);
- `facilities`: câte un card pentru fiecare facilitate – `closed` (dezactivată), `under_maintenance` (o închidere în
  ziua respectivă; are prioritate), `university_activity` (activități USV în zi) sau `operational`, cu `statusLabel`
  și `note` (ex. „Astăzi · 14:00–16:00”, „Curs · 10:00–12:00 (+1)”);
- `activeIncident`: închiderea activă din zi (cea în desfășurare, altfel cea mai devreme), în forma `Incident`, sau
  `null`.

### Închidere de mentenanță (KAN-56, KAN-57, KAN-58, KAN-78)

Doar administratori.

| Endpoint | Ce face |
|---|---|
| `POST /admin/incidents/preview` | impactul blocării, **fără să modifice nimic** (KAN-56) |
| `POST /admin/incidents` | aplică blocarea (201, `Location`), atomic (KAN-57) |
| `GET /admin/incidents?status=&facilityId=&from=&to=&page=&pageSize=` | lista blocărilor din zilele cerute (KAN-78) |
| `GET /admin/incidents/{id}` | detaliile (`Incident`: facilitate, tip, stare, contoare, autor) |
| `GET /admin/incidents/{id}/log` | istoricul intervenției, în ordine cronologică (KAN-78) |
| `POST /admin/incidents/{id}/reopen` | deblocare anticipată, după confirmarea siguranței (KAN-58) |

#### Previzualizarea (KAN-56)

`POST /admin/incidents/preview` primește același corp ca blocarea (`IncidentCreate`:
`facilityId`, `type`, `startTime`, `endTime`, `publicReason` 5–300 caractere, opțional `internalNote` ≤ 500,
`notifyChannels` din `push` / `email` / `sms` / `in_app`, implicit `["sms","push","email"]`; `confirmed` este ignorat)
și răspunde cu impactul, **fără să modifice nimic** (nicio rezervare, blocare, notificare sau intrare în jurnal):

| Câmp | Ce conține |
|---|---|
| `affectedBookings` | rezervările active suprapuse care nu s-au terminat, în ordinea orei: `bookingId`, `code`, `userName`, `userRole`, `startTime`, `endTime`, `quotaWillBeRefunded` |
| `affectedCount`, `quotaRefunds` | câte rezervări se anulează și câtor studenți li se restituie cota (doar studenții au cotă inclusă) |
| `waitlistInformed` | câte persoane (distincte) așteaptă un interval din perioadă: primesc doar o informare, nu o ofertă |
| `durationHours`, `channels` | durata și canalele (fără duplicate) |
| `impactToken` | amprenta impactului: `<nr. rezervări afectate>.<HMAC-SHA256>`, cu o cheie a serverului, peste facilitate, interval și rezervările afectate |

Reguli:

- facilitate inexistentă → `404`;
- început și sfârșit la ore fixe, sfârșitul după început și în viitor, începutul cel mult în ora curentă (o urgență
  poate începe „acum”), durata cel mult 7 zile → altfel `422 INVALID_TIME_RANGE`. Blocarea poate trece peste noapte
  și peste mai multe zile;
- facilitatea este deja închisă pentru mentenanță în acel interval → `409 INCIDENT_OVERLAP` (cu codul `INC-…` în
  `detail`). O activitate USV nu oprește blocarea;
- fără cheia serverului amprenta nu poate fi fabricată.

#### Blocarea (KAN-57)

`POST /admin/incidents` primește același corp, cu `confirmed: true` (altfel `422 CONFIRMATION_REQUIRED`) și, opțional,
`impactToken` din previzualizare (extensie: dacă între timp a apărut sau s-a anulat o rezervare, răspunsul este
`409 IMPACT_CHANGED_REVIEW_REQUIRED` cu `extensions.previousAffected` și `currentAffected`). Aceleași reguli ca la
previzualizare (`404`, `422 INVALID_TIME_RANGE`, `409 INCIDENT_OVERLAP`), apoi, **într-o singură tranzacție**:

1. facilitatea este blocată (`SELECT … FOR UPDATE`) cât timp se reverifică impactul, ca o rezervare simultană să nu
   se strecoare;
2. se creează incidentul (`status = active`, nota internă și canalele) și un rând în `blocked_slots` cu `incident_id`
   (motiv `cleaning` / `repair` / `maintenance`, după tip, iar descrierea este motivul public): intervalul nu mai
   poate fi rezervat (`409 FACILITY_UNDER_MAINTENANCE`) și apare ca `maintenance` în calendar;
3. rezervările suprapuse care nu s-au terminat sunt anulate (`cancelledBy = maintenance`, motivul public în
   `cancelReason`); studenților li se restituie cota. Locurile eliberate **nu** se oferă listei de așteptare;
4. notificări în aplicație: câte una pentru fiecare rezervare anulată (categoria `incident_urgent` pentru
   `urgent_cleaning` și `equipment_failure`, altfel `maintenance`) și câte una, de informare, pentru fiecare persoană
   care așteaptă un interval din perioadă (intrarea ei rămâne pe listă);
5. jurnal: `booking_cancelled` și `quota_refunded` (studenți) pentru fiecare rezervare, `notification_sent` pentru
   fiecare persoană notificată și `maintenance_closure` (autor: administratorul), toate cu `incident_id`.

Orice eroare anulează tot (nu rămâne o facilitate blocată fără rezervările anulate sau invers). Contoarele
incidentului (`affectedBookings`, `quotasRefunded`, `notifiedUsers` = persoane distincte) se salvează la blocare.

Starea afișată: o blocare `active` a cărei perioadă s-a încheiat apare ca `closed`.

#### Lista și istoricul (KAN-78)

- `GET /admin/incidents` – blocările care închid facilitatea măcar o parte din zilele `from`–`to` (ora locală;
  implicit azi, iar `to` implicit = `from`; `to` înaintea lui `from` → `400`), în ordinea începerii, cu paginare
  (`pageSize` max. 100). O blocare redeschisă anticipat contează doar până la ora redeschiderii. Filtre opționale:
  `status` (`active`, `reopened_early`, `closed` – starea afișată) și `facilityId`.
- `GET /admin/incidents/{id}/log` – intrările din jurnal legate de blocare (`AuditLogEntry`), de la cea mai veche:
  rezervările anulate, cotele restituite, notificările, blocarea și deblocarea anticipată. Incident inexistent → `404`.

#### Deblocarea anticipată (KAN-58)

`POST /admin/incidents/{id}/reopen` cu `{ "reopenFrom": "...", "safetyConfirmed": true }`:

- `safetyConfirmed` diferit de `true` → `422 SAFETY_CONFIRMATION_REQUIRED` (echipa tehnică a confirmat siguranța);
- incidentul nu mai este activ (deja redeschis sau perioada s-a încheiat) → `409 INCIDENT_NOT_ACTIVE`;
- `reopenFrom` la oră fixă, în perioada blocării (de la început inclusiv, până la sfârșit exclusiv) și nu într-o oră
  trecută → altfel `422 INVALID_TIME_RANGE`.

Într-o singură tranzacție: intervalul blocat se scurtează până la `reopenFrom` (sau dispare, dacă `reopenFrom` este
începutul), deci orele rămase **redevin libere**; incidentul devine `reopened_early` (`reopenedAt` = ora de
redeschidere; în DB se mai păstrează momentul acțiunii și administratorul). Rezervările anulate de blocare
**nu se reactivează**: titularii celor din orele redeschise primesc o notificare (`reopening`) că pot rezerva din
nou, iar locurile se oferă listei de așteptare, ca la o anulare obișnuită. Jurnal: `facility_reopened`
(administratorul) și `notification_sent` (sistemul). Contoarele incidentului rămân cele de la blocare.

Bază de date existentă: rulează `database/migrations/2026-12-03_incident_reopen_from_start.sql` (permite
redeschiderea chiar de la începutul blocării).

Livrarea pe canalele alese trece prin coada de reîncercare (`/admin/notification-deliveries`, KAN-84); e-mailul se
trimite real cu `EMAIL_MODE=smtp` (KAN-49), SMS și push sunt simulate. Cota lunară nu există încă: restituirea
înseamnă că rezervarea anulată nu se mai socotește.

### Jurnal de acțiuni (KAN-59)

Fiecare acțiune se salvează cu **cine** (`actor`: id, nume, rol; `null` = sistemul), **ce** (`type`, `title`,
`description`, `result`, `reference` – ex. codul rezervării) și **când** (`occurredAt`, ora locală cu offset).

- `GET /admin/audit-log` – doar administratori. Filtre opționale: `date` (ziua, ora locală), `type`
  (`AuditEventType`), `facilityId`, `actorId`; paginare `page` / `pageSize` (max. 100). Cele mai noi primele.
- `GET /admin/audit-log/export?date=YYYY-MM-DD` – CSV pentru Excel (UTF-8 cu BOM, separator `;`), cel mult
  10 000 de rânduri, cu `Cache-Control: no-store`. Celulele care încep cu `=`, `+`, `-`, `@` primesc un `'`
  în față (Excel nu le execută ca formule). `format=xlsx` din Swagger nu este implementat încă (400).

Ce se înregistrează acum:

| Acțiune | `type` | Autor |
|---|---|---|
| rezervare nouă (`POST /bookings`) | `reservation_confirmed` | titularul |
| rezervare din lista de așteptare (acceptarea ofertei) | `reservation_confirmed` (+ `booking_cancelled` pentru cea mutată) | titularul |
| anulare (`POST /bookings/{id}/cancel`) | `booking_cancelled` | titularul sau **administratorul** care a anulat |
| oferta din lista de așteptare | `notification_sent` | sistemul |
| închidere de mentenanță (`POST /admin/incidents`) | `maintenance_closure`, `booking_cancelled`, `quota_refunded` | administratorul |
| notificările închiderii | `notification_sent` | sistemul |
| anulare administrativă (`POST /admin/bookings/{id}/cancel`) | `booking_cancelled`, `quota_refunded` | administratorul |
| deblocare anticipată (`POST /admin/incidents/{id}/reopen`) | `facility_reopened` | administratorul |
| notificările redeschiderii | `notification_sent` | sistemul |
| suspendare / reactivare (`PATCH /admin/users/{id}/access`) | `user_access_changed` | administratorul |
| consultarea unui profil (`GET /admin/users/{id}`) | `user_profile_viewed` | administratorul |
| facilitate nouă (`POST /admin/facilities`) | `facility_created` | administratorul |
| facilitate modificată (`PUT /admin/facilities/{id}`) | `facility_updated` (+ `notification_sent` pentru ofertele din lista de așteptare) | administratorul |
| facilitate dezactivată (`DELETE /admin/facilities/{id}`) | `facility_deactivated` | administratorul |
| preferințe salvate (`PUT /admin/me/preferences`), doar dacă s-a schimbat ceva | `preferences_updated` | administratorul |

Garanții:

- intrarea se scrie **în aceeași tranzacție** cu acțiunea (`AuditService.record()` nu face commit): o acțiune
  eșuată nu lasă urme, iar dacă jurnalul nu poate fi scris, acțiunea este anulată;
- jurnalul nu poate fi modificat sau șters (trigger în DB, KAN-13);
- endpoint-urile de administrare noi folosesc `AuditService(db).record(tip, titlu, actor_id=..., ...)`
  înainte de commit (KAN-55…KAN-58 vor înregistra activitățile, închiderile și redeschiderile).

### Reguli de rezervare

- exact 60 de minute, începând la oră fixă, în programul facilității (implicit 08:00–21:00, KAN-82);
- nu se rezervă în trecut;
- o facilitate acceptă maximum `capacity` rezervări simultane (Bazin = 4);
- intervalele blocate (curs, eveniment, mentenanță) nu pot fi rezervate;
- anularea / mutarea se face cu cel puțin 2 ore înainte (o rezervare neplătită se poate anula oricând);
- studenții și cadrele didactice au 4 rezervări pe lună la preț redus, apoi preț întreg; publicul extern plătește
  mereu prețul întreg (vezi „Plata rezervărilor”).

### Erori

Format RFC 7807 (`application/problem+json`) cu câmpul `code`:

| Status | `code` |
|---|---|
| 400 | `VALIDATION_ERROR` |
| 401 | `UNAUTHORIZED` |
| 403 | `FORBIDDEN`, `ACCOUNT_SUSPENDED` |
| 404 | `NOT_FOUND` |
| 409 | `FACILITY_NAME_TAKEN`, `FACILITY_HOURS_CONFLICT`, `FACILITY_CAPACITY_CONFLICT`, `FACILITY_HAS_FUTURE_BOOKINGS`, `FACILITY_ALREADY_INACTIVE`, `ADMIN_ACCESS_PROTECTED`, `ACCOUNT_UNVERIFIED`, `ACCESS_UNCHANGED`, `BOOKING_NOT_ACTIVE`, `INCIDENT_OVERLAP`, `IMPACT_CHANGED_REVIEW_REQUIRED`, `INCIDENT_NOT_ACTIVE`, `ACTIVITY_CONFLICTS_WITH_BOOKINGS`, `ACTIVITY_OVERLAPS_ACTIVITY`, `ACTIVITY_CANCELLED`, `ACTIVITY_ALREADY_ENDED`, `SLOT_ALREADY_BOOKED`, `USER_ALREADY_BOOKED`, `FACILITY_UNDER_MAINTENANCE`, `SLOT_BLOCKED_BY_UNIVERSITY_ACTIVITY`, `INVALID_BOOKING_STATE`, `ALREADY_ON_WAITLIST`, `SLOT_IS_FREE_BOOK_DIRECTLY`, `WAITLIST_NOT_AVAILABLE_FOR_BLOCKED_SLOT`, `SLOT_NO_LONGER_AVAILABLE`, `OFFER_EXPIRED`, `NO_ACTIVE_OFFER` |
| 422 | `CONFIRMATION_REQUIRED`, `SAFETY_CONFIRMATION_REQUIRED`, `INVALID_RECURRENCE`, `ACTIVITY_ALREADY_STARTED`, `INVALID_TIME_RANGE`, `OUTSIDE_OPENING_HOURS`, `SLOT_IN_THE_PAST`, `CANCELLATION_WINDOW_EXPIRED`, `MODIFICATION_WINDOW_EXPIRED` |

## Structura

```
app/
  main.py            aplicația, CORS, tratarea erorilor
  core/              configurare, conexiune DB, erori, ore locale, JWT (security.py)
  models/            tabelele (SQLAlchemy)
  schemas/           formatul JSON (Pydantic)
  repositories/      interogările SQL
  services/          regulile de business (sso/: furnizori SSO, PKCE, roluri)
  routers/           endpoint-urile HTTP
docker/              start.py (pornirea backend-ului în Docker, KAN-89)
database/            schema.sql, seed.sql, migrations/ (modificări pentru baze existente),
                     alembic/ (migrările Alembic, KAN-15)
tests/               teste pytest pe PostgreSQL
```

Fluxul unei cereri: **router → service → repository → model**.

##

- Id-urile sunt numere întregi (în Swagger: UUID).
- Facilitatea are `type` și `capacity` (4 culoare la bazin); intervalele din calendar au `capacity` și `freeSpots`.
- `sports`, `amenities`, `description`, `imageUrl` și programul se păstrează pe fiecare facilitate (KAN-82); codurile și etichetele sunt în `app/services/facility_catalog.py`. O facilitate dezactivată nu se poate reactiva din API (Swagger nu are un endpoint pentru asta).
- Statusurile rezervării în baza de date sunt `confirmed`, `cancelled`, `completed`; API-ul arată în plus `pending_payment` (rezervare confirmată în baza de date, dar încă neplătită). Rezervările cu `replaced_booking_id` sunt mutări (păstrează tariful și plata, nu folosesc o rezervare la preț redus în plus). Notificările se salvează în `notifications`, dar endpoint-ul `/notifications` vine cu Epic 8. Lista de așteptare nu are încă statusul intermediar `awaiting_transfer` din Swagger: acceptarea se face într-o singură tranzacție. QR-ul a fost scos din proiect.
- Anularea salvează motivul (`cancelReason`, max. 300 de caractere, opțional) și autorul (`cancelledBy`: `user` sau `administrator`) în coloanele `cancel_reason` și `cancelled_by` din `bookings`. `canReleaseEarly`, `replacedBookingId` și `quotaRefunded` nu sunt returnate.
- `PATCH /users/me` modifică numele (nu există coloană pentru `mobileNumber`); `GET /users/me` nu returnează `faculty`, `department`, `campus`, `mobileNumber`.
- Autentificare: sunt implementate doar `/auth/sso/login` și `/auth/sso/callback` (cu SSO simulat). Lipsesc `/auth/refresh`, `/auth/logout` și login-ul extern (KAN-20). Răspunsul callback-ului are în plus `redirectTo` (ruta cerută la login).
