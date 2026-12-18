# USV Sport – Backend

API-ul aplicației **Campus Sports Booking** (proiect IP, Echipa 2): rezervarea facilităților sportive din
campusul Universității „Ștefan cel Mare” din Suceava. Construit cu **FastAPI** și **PostgreSQL**.

**Ce oferă:**

- autentificare cu SSO-ul universității (simulat în dezvoltare) și roluri: student, cadru didactic, public extern,
  administrator;
- catalogul facilităților, calendarul de disponibilitate și rezervări de câte o oră, cu plată și chitanță;
- lista de așteptare cu oferte automate, notificări în aplicație și pe e-mail, remindere;
- evaluări ale facilităților și sesizări (cu fotografie);
- zona de administrare: facilități, orarul universitar (inclusiv import din CSV), închideri de mentenanță,
  utilizatori, plăți, rapoarte (PDF / Excel), gradul de ocupare, raport lunar pe e-mail, jurnal de acțiuni.

## Cuprins

- [Tehnologii](#tehnologii)
- [Pornire rapidă](#pornire-rapidă)
- [Autentificare pentru testare](#autentificare-pentru-testare)
- [Configurare](#configurare)
- [Baza de date](#baza-de-date)
- [Teste și calitatea codului](#teste-și-calitatea-codului)
- [Arhitectura](#arhitectura)
- [Documentație](#documentație)
- [Ghid pentru dezvoltare](#ghid-pentru-dezvoltare)
- [Depanare](#depanare)

## Tehnologii

| Zonă | Ce folosim |
|---|---|
| Limbaj | Python 3.10+ |
| Framework web | FastAPI, Uvicorn |
| Bază de date | PostgreSQL 16, SQLAlchemy 2, psycopg 3 |
| Migrări | Alembic |
| Validare | Pydantic 2 |
| Autentificare | JWT (PyJWT), OpenID Connect cu PKCE |
| Fișiere | openpyxl (Excel), fpdf2 (PDF) |
| Monitorizare | loguri JSON, Sentry (opțional) |
| Teste și stil | pytest, ruff |
| Rulare | Docker Compose (opțional) |

## Pornire rapidă

### Varianta A: Docker (cel mai simplu)
Ai nevoie doar de [Docker Desktop](https://www.docker.com/products/docker-desktop/) (pornit). Pornește tot
proiectul (backend, frontend, PostgreSQL, Mailpit) cu datele de test. Comenzile se rulează într-un terminal
deschis în folderul proiectului de backend (unde este `docker-compose.yml`):

```bash
copy .env.example .env        # Windows; apoi completează JWT_SECRET (vezi „Configurare”)
docker compose up --build
```

Frontend-ul se ia din folderul `../../Frontend/Frontend` (altă cale: `FRONTEND_DIR` în `.env`).
Implicit, el folosește datele lui de test (mock). Ca să fie conectat la backend-ul din Docker, pune în `.env`:

```bash
FRONTEND_USE_MOCK_API=false
```

și pornește din nou cu `docker compose up --build` (frontend-ul se reconstruiește cu noua setare).

Baza din Docker este separată de cea din pgAdmin (portul 5434). Parola administratorului se setează în
container, după pornire:

```bash
docker compose exec backend python -m app.cli seteaza-parola admin@usm.ro
```

### Varianta B: local (Windows / PyCharm)

Ai nevoie de Python 3.10+ și PostgreSQL 16 (cu pgAdmin 4).

1. **Mediul virtual și pachetele** (în terminalul din PyCharm, în folderul proiectului):

   ```bash
   python -m venv .venv
   .venv\Scripts\activate
   pip install -r requirements-dev.txt
   ```

2. **Configurarea**: copiază `.env.example` ca `.env` și completează `DATABASE_URL` (parola ta de PostgreSQL) și
   `JWT_SECRET` (vezi [Configurare](#configurare)).

3. **Baza de date**: în pgAdmin creează baza goală `db_campus_sports` (aceeași ca în
   `DATABASE_URL` din `.env`). Apoi, în terminalul de la pasul 1 (în folderul proiectului,
   unde este `alembic.ini`, cu mediul virtual activat):

   ```bash
   alembic upgrade head
   ```

   La final, în pgAdmin → *Query Tool* pe baza `db_campus_sports`, deschide fișierul
   `database/seed.sql` din folderul proiectului și rulează-l (conturile și facilitățile de test).

4. **Serverul**:

   ```bash
   uvicorn app.main:app --reload
   ```

   Swagger UI: <http://localhost:8000/docs>. Verificare rapidă: <http://localhost:8000/v1/health>.

După un `git pull`, rulează din nou `pip install -r requirements-dev.txt` și `alembic upgrade head`.

## Autentificare pentru testare

SSO-ul real al universității nu este disponibil, așa că în dezvoltare se folosește un **furnizor simulat**
(`SSO_MODE=mock`), cu același flux.

1. Deschide în browser <http://localhost:8000/v1/auth/sso/login>.
2. Alege un cont (student, cadru didactic, administrator etc.).
3. Copiază `accessToken` din răspunsul JSON.
4. În Swagger apasă **Authorize** și lipește token-ul. Token-ul este valabil 60 de minute; cu `refreshToken`
   din același răspuns, `POST /v1/auth/refresh` dă unul nou, iar `POST /v1/auth/logout` încheie sesiunea.

**Cu e-mail și parolă** (pagina „Cont USV” din frontend; în `.env.local` al frontend-ului:
`VITE_API_BASE_URL=http://localhost:8000/v1`):

- studenții și cadrele didactice își creează singuri contul (`POST /v1/auth/register`, apoi `POST /v1/auth/login`);
- **administratorul** nu își poate crea cont din aplicație. Parola i se setează din terminal, din folderul
  proiectului, cu `.venv` activat (parola se cere de două ori și nu apare pe ecran; cel puțin 12 caractere):

  ```
  python -m app.cli seteaza-parola admin@usm.ro
  ```

  Aceeași comandă setează parola oricărui cont existent (de exemplu `andrei.munteanu@student.usv.ro`, pentru
  testare); conturile din datele de pornire nu au parolă până atunci.

**Publicul extern** își creează un cont separat, cu o adresă de e-mail personală:

1. `POST /v1/auth/external/register` cu `name`, `email`, o parolă de cel puțin 10 caractere și `acceptTerms: true`.
2. Deschide linkul primit prin e-mail (`POST /v1/auth/external/verify-email`); linkul expiră după 24 de ore.
3. Intră cu `POST /v1/auth/external/login`. După verificare, primește același tip de token de acces și sesiune
   cu reînnoire folosit de conturile USV.

Cu `EMAIL_MODE=simulated` e-mailul nu este expediat; pentru fluxul complet local configurează SMTP/Mailpit
conform [secțiunii de e-mail](#configurare).

Toate endpoint-urile cer token, în afară de `/health`, `/auth/sso/*`, `/auth/register`, `/auth/login`,
`/auth/external/register`, `/auth/external/verify-email`, `/auth/external/login`, `/auth/refresh`, `/sports`,
`/amenities` și `/rules`. Zona `/admin/*` este doar pentru administratori. Detalii:
[docs/api.md](docs/api.md#2-autentificare-și-roluri).

## Configurare

Setările se citesc din fișierul `.env` (model: [.env.example](.env.example)). **`.env` nu se urcă pe GitHub.**

| Variabilă | Obligatorie | Ce face |
|---|---|---|
| `DATABASE_URL` | da | conexiunea la PostgreSQL, ex. `postgresql+psycopg://postgres:PAROLA@localhost:5432/db_campus_sports` |
| `JWT_SECRET` | da | cheia JWT, minim 32 de caractere; generare: `python -c "import secrets; print(secrets.token_urlsafe(48))"` |
| `TEST_DATABASE_URL` | nu | baza testelor (implicit: numele din `DATABASE_URL` + `_test`) |
| `EMAIL_MODE`, `SMTP_*` | nu | trimiterea reală a e-mailurilor (implicit simulată); vezi [docs/operare.md](docs/operare.md#e-mail) |
| `LOG_FORMAT`, `LOG_LEVEL` | nu | logurile: `json` (implicit) sau `text` (lizibil în PyCharm) |
| `SENTRY_DSN` | nu | monitorizarea erorilor în Sentry (implicit oprită) |
| `FRONTEND_URL` | nu | adresa frontend-ului, pentru linkurile din e-mailuri |

Restul setărilor (timpul de plată, reîncercările, procesul din fundal, SSO, Docker) au valori implicite potrivite și
sunt descrise în `.env.example`.

## Baza de date

Structura este versionată cu **Alembic**; comenzile se rulează din folderul proiectului:

| Comandă | Ce face |
|---|---|
| `alembic upgrade head` | aduce baza la zi (pe o bază goală creează toată structura) |
| `alembic current` | arată revizia bazei (`… (head)` = la zi) |
| `alembic revision -m "descriere" --rev-id 0008` | creează o migrare nouă |

Tabelele, regulile garantate de PostgreSQL, datele de pornire și aducerea la zi a unei baze mai vechi:
[docs/baza-de-date.md](docs/baza-de-date.md).

## Teste și calitatea codului

Testele rulează pe un PostgreSQL real, într-o bază separată. Creează o dată în pgAdmin baza goală
`db_campus_sports_test`; la fiecare rulare ea se golește și se recreează automat (migrările Alembic + `seed.sql`).

```bash
pytest                    # toate testele
pytest tests/test_ratings.py -q
ruff check .              # erori și stil (PEP 8)
ruff format --check .     # formatarea
```

Testele folosesc un „acum” fix (luni, 7 ianuarie 2030, 09:00), deci rezultatele nu depind de ziua rulării.
Testele nu trimit e-mailuri și nu contactează servicii externe.

## Arhitectura

Fiecare cerere trece prin aceleași straturi:

```text
router  →  service  →  repository  →  model
(HTTP)     (reguli)    (interogări)   (tabele)
```

- **router** – endpoint-ul: citește cererea, verifică autentificarea, întoarce răspunsul;
- **service** – regulile de business și tranzacția (commit / rollback);
- **repository** – interogările SQL, fără reguli;
- **model** – tabelele (SQLAlchemy); **schema** – forma JSON (Pydantic).

```text
app/
  main.py          aplicația: routere, middleware, tratarea erorilor
  core/            configurare, conexiunea DB, erori, ore locale, JWT, loguri, monitorizare
  models/          tabelele (SQLAlchemy)
  schemas/         forma JSON a cererilor și răspunsurilor (Pydantic)
  repositories/    interogările SQL
  services/        regulile de business (sso/ = furnizorii de autentificare)
  routers/         endpoint-urile HTTP (admin_* = zona de administrare)
  assets/          fonturile pentru PDF
database/
  alembic/         migrările Alembic (versions/ și sql/)
  schema.sql       structura completă, într-un singur fișier
  seed.sql         datele de test
  migrations/      scripturi vechi, doar pentru bazele create înainte de Alembic
  exemple/         fișiere de exemplu (ex. orarul pentru import)
docker/            pornirea backend-ului în Docker
docs/              documentația detaliată
tests/             testele (pytest)
```

Principii urmate peste tot:

- **erori uniforme**: orice eroare are formatul RFC 7807, cu un `code` stabil (ex. `SLOT_ALREADY_BOOKED`);
- **tranzacții complete**: o acțiune și efectele ei (notificări, jurnal, rambursări) se salvează împreună sau deloc;
- **reguli și în baza de date**: capacitatea facilităților, unicitatea evaluărilor, jurnalul care nu poate fi
  modificat etc. sunt garantate și de PostgreSQL;
- **fără date sensibile în loguri**: token-urile, e-mailurile și valorile SQL sunt ascunse automat.

## Documentație

| Document | Conține |
|---|---|
| [docs/api.md](docs/api.md) | toate endpoint-urile, regulile lor, codurile de eroare, diferențele față de Swagger |
| [docs/baza-de-date.md](docs/baza-de-date.md) | tabelele, diagrama, constrângerile, migrările, datele de test |
| [docs/operare.md](docs/operare.md) | Docker, procesul din fundal, configurarea e-mailului, logurile și Sentry |
| Swagger UI | <http://localhost:8000/docs> (generat din cod, mereu la zi) |

## Ghid pentru dezvoltare

### Un endpoint nou

1. **Schema** în `app/schemas/` (moștenește `CamelModel`, ca JSON-ul să fie în `camelCase`).
2. **Repository** în `app/repositories/` pentru interogările noi.
3. **Service** în `app/services/`: regulile, erorile (`ConflictError`, `UnprocessableError` etc., cu `code`),
   jurnalul (`AuditService.record`) și `commit`.
4. **Router** în `app/routers/`: declară `CurrentUser` (autentificare) și, la nevoie, `require_roles(...)`.
   Un endpoint de administrare se pune într-un router inclus în `admin_router` (garda se aplică automat).
5. **Teste** în `tests/`, pentru cazul reușit, erori și acces (401 / 403).
6. **Documentația** în `docs/api.md`.

### O schimbare în baza de date

1. `alembic revision -m "descriere" --rev-id 0008` și scrie migrarea (SQL-ul poate sta în `database/alembic/sql/`);
2. aceeași schimbare în `database/schema.sql` și în modelul din `app/models/`;
3. `alembic upgrade head`, apoi `pytest`: `tests/test_alembic.py` pică dacă migrarea și `schema.sql` diferă.

### Convenții

- comentarii și mesaje de eroare în **română**, pe fiecare funcție și pe logica mai puțin evidentă;
- înainte de commit: `ruff check .`, `ruff format .` și `pytest` fără erori;
- mesajul de commit începe cu task-ul din Jira, ex. `KAN-108: evaluarea facilității după rezervare`;
- **nu se urcă** `.env`, parole, chei sau tokenuri (sunt în `.gitignore`) și nu se folosește `git push --force`.

## Depanare

| Problemă | Soluție |
|---|---|
| aplicația nu pornește: `jwt_secret` … `at least 32 characters` | pune în `.env` un `JWT_SECRET` de cel puțin 32 de caractere |
| `alembic`: `UnicodeDecodeError` | `alembic.ini` trebuie să rămână fără diacritice (Windows îl citește cu altă codare) |
| `alembic upgrade head`: „Baza de date are deja tabele” | baza a fost creată fără Alembic: vezi [docs/baza-de-date.md](docs/baza-de-date.md#6-baze-create-înainte-de-alembic) |
| `pytest` se oprește: baza `_test` | creează în pgAdmin baza goală `db_campus_sports_test` (sau setează `TEST_DATABASE_URL`) |
| `pytest`: „must be owner of schema public” | folosește pentru baza de test un utilizator care deține baza (ex. `postgres`) |
| `connection refused` la pornire | PostgreSQL nu rulează sau portul din `DATABASE_URL` este altul (5432 / 5433) |
| e-mailurile nu apar în Mailpit | `EMAIL_MODE=smtp` în `.env`, Mailpit pornit, serverul repornit; livrarea pleacă în maximum 15 secunde |
| `401` în Swagger | token-ul a expirat (60 de minute) sau sesiunea a fost încheiată: ia unul nou din `/v1/auth/sso/login` (sau cu `/v1/auth/refresh`) |
| la teste apare „[sentry] … SETUP_CHECKLIST.md” | este doar o informare a pachetului Sentry; o ascunzi cu `SENTRY_AGENT_HINTS=0` în `.env` |
