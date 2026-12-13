# Rulare și operare

Cum se pornește aplicația în Docker, ce face procesul din fundal, cum se configurează e-mailul și cum se citesc
logurile. Pentru pornirea obișnuită (PyCharm) vezi [README](../README.md#pornire-rapidă).

## Cuprins

1. [Docker Compose](#docker-compose)
2. [Procesul din fundal](#procesul-din-fundal)
3. [E-mail](#e-mail)
4. [Loguri și monitorizarea erorilor](#loguri-și-monitorizarea-erorilor)

## Docker Compose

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

## Procesul din fundal

Pornește odată cu aplicația (`lifespan` din `app/main.py`) și rulează la fiecare
`NOTIFICATION_WORKER_INTERVAL_SECONDS` (implicit 15 secunde), într-un fir separat, ca să nu blocheze cererile HTTP.
O rundă are pașii (`app/services/notification_worker.py`):

| Pas | Ce face |
|---|---|
| plățile expirate | anulează rezervările neplătite la timp și oferă intervalul listei de așteptare |
| reminderele | pune în coadă reminderul rezervărilor care încep peste `REMINDER_LEAD_MINUTES` (KAN-51) |
| raportul lunar | în primele zile ale lunii, trimite administratorilor raportul lunii trecute (KAN-113) |
| livrarea notificărilor | trimite livrările din coadă și reîncercările scadente (KAN-84) |

Pașii sunt independenți: o eroare într-unul este scrisă în log, iar ceilalți rulează mai departe. Mai multe procese
pot rula simultan (`SELECT … FOR UPDATE SKIP LOCKED`): nicio livrare și niciun raport nu pleacă de două ori.
Procesul se oprește cu `NOTIFICATION_WORKER_ENABLED=false` (în teste este mereu oprit).

## E-mail

Implicit (`EMAIL_MODE=simulated`) nu pleacă niciun e-mail: livrările reușesc „pe hârtie”. Pentru trimitere reală
se folosește un server SMTP.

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

În Docker Compose, Mailpit pornește automat, iar backend-ul îl folosește direct.

## Loguri și monitorizarea erorilor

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
