# Referința API

Toate căile au prefixul **`/v1`** (ex. `GET /v1/facilities`). Documentația interactivă, generată din cod, este în
Swagger UI: <http://localhost:8000/docs>. Acest document explică **regulile** din spatele endpoint-urilor; pentru
forma exactă a cererilor și răspunsurilor, Swagger este sursa de adevăr.

## Cuprins

1. [Convenții](#1-convenții)
2. [Autentificare și roluri](#2-autentificare-și-roluri)
3. [Facilități și disponibilitate](#3-facilități-și-disponibilitate)
4. [Rezervări](#4-rezervări)
5. [Plăți](#5-plăți)
6. [Lista de așteptare](#6-lista-de-așteptare)
7. [Notificări](#7-notificări)
8. [Evaluări și sesizări](#8-evaluări-și-sesizări)
9. [Administrare](#9-administrare)
10. [Coduri de eroare](#10-coduri-de-eroare)
11. [Diferențe față de contractul Swagger](#11-diferențe-față-de-contractul-swagger)

## 1. Convenții

| Subiect | Regulă |
|---|---|
| Autentificare | antetul `Authorization: Bearer <JWT>` pe toate endpoint-urile, în afară de `/health`, `/auth/sso/*`, `/auth/register`, `/auth/login`, `/auth/refresh`, `/sports`, `/amenities` și `/rules` (vezi secțiunea 2) |
| JSON | câmpurile sunt în `camelCase` (`startTime`, `facilityId`); câmpurile necunoscute sunt refuzate acolo unde contractul o cere |
| Ore | ISO 8601 cu offset (`2030-01-08T10:00:00+02:00`); în baza de date se păstrează ora locală (Europe/Bucharest). O oră fără offset este considerată oră locală |
| Paginare | `page` (de la 1) și `pageSize` (de obicei max. 100); răspunsul are `page`, `pageSize`, `totalItems`, `totalPages` |
| Erori | format RFC 7807 (`application/problem+json`) cu un `code` stabil, pe care frontend-ul îl poate folosi (secțiunea 10) |
| Identificatorul cererii | fiecare răspuns are antetul `X-Request-ID`; la o eroare 500 el apare și în `extensions.requestId` |
| Id-uri | numere întregi (contractul Swagger folosește UUID) |
| Date sensibile | răspunsurile cu date de plată sau exporturile au `Cache-Control: no-store` |

## 2. Autentificare și roluri

### Autentificarea cu SSO (KAN-19)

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

**JWT**: semnat HS256 cu `JWT_SECRET`; claim-uri `sub` (id utilizator), `role`, `exp` (+ `iat`, `token_use`);
valabilitate 60 de minute (`JWT_ACCESS_TTL_MINUTES`). Token-ul de acces are și `sid`, sesiunea din care face parte.
Fiecare tip de JWT (acces, `state`, cod SSO, linkul de anulare rapidă) are o cheie derivată proprie, deci nu pot fi
folosite unul în locul altuia.

### Contul USV cu e-mail și parolă

Varianta folosită acum de pagina „Cont USV” din frontend, alături de SSO. Doar pentru adresele instituționale:
`@student.usv.ro` → student, `@usm.ro` → cadru didactic.

| Metodă | Cale | Ce face |
|---|---|---|
| POST | `/auth/register` | `{email, password, firstName, lastName}` → contul nou, autentificat imediat (`201`) |
| POST | `/auth/login` | `{email, password}` → token-urile |

- Răspunsul este `AuthTokens` (ca la SSO: `accessToken`, `refreshToken`, `expiresIn`, `user`) plus `token`, egal cu
  `accessToken`, câmpul citit de frontend. Fiecare autentificare deschide o sesiune, deci `/auth/refresh` și
  `/auth/logout` funcționează la fel.
- Parola are 8–128 caractere și nu poate fi doar din spații; numele au 1–50 de caractere. Adresa se salvează cu
  litere mici. Câmpuri în plus sau date invalide → `400`.
- **Adresa nu se confirmă pe e-mail** (deocamdată). De aceea o adresă care are deja cont – creat prin SSO, din
  datele de pornire sau înregistrat înainte – nu poate primi parolă de aici: `409 EMAIL_ALREADY_REGISTERED`.
  Altfel oricine ar putea pune o parolă pe contul altcuiva. Conturile existente intră în continuare prin SSO.
- Cont inexistent, cont fără parolă (doar SSO) și parolă greșită primesc același `401 INVALID_CREDENTIALS`, iar
  verificarea durează la fel de mult: răspunsul nu arată ce adrese au cont.
- După 5 parole greșite consecutive, autentificarea cu parolă a contului se blochează 15 minute (`429
  LOGIN_LOCKED`, cu `extensions.retryAfterSeconds`); o autentificare reușită resetează contorul. SSO-ul nu este
  afectat de blocare.
- Abia după parola corectă: cont de public extern → `403 EXTERNAL_ACCOUNT`, cont suspendat → `403 ACCOUNT_SUSPENDED`.
- **Administratorii** intră din aceeași pagină, dar nu își pot crea cont de aici: înregistrarea dă doar rolul din
  adresă (student sau cadru didactic), iar adresa unui cont existent este refuzată. Parola unui administrator se
  setează doar pe server: `python -m app.cli seteaza-parola <email>` (`app/cli.py`), cu cel puțin 12 caractere,
  citită de la tastatură fără să fie afișată. Comanda funcționează pentru orice cont existent (nu și pentru publicul
  extern), resetează blocarea și încheie sesiunile deschise ale contului.
- Parola se păstrează doar ca hash scrypt, cu sare aleatoare (`app/core/passwords.py`), în `users.password_hash`.
  Conturile doar SSO au acolo un marcaj care nu se potrivește cu nicio parolă.

Pentru frontend: `VITE_API_BASE_URL=http://localhost:8000/v1` în `.env.local`.

### Sesiunea: reînnoirea și deconectarea

Fiecare autentificare SSO deschide o **sesiune** (tabela `auth_sessions`). `refreshToken` nu este un JWT, ci un șir
aleator de 256 de biți; în baza de date se păstrează doar amprenta lui SHA-256. Valabilitate: 7 zile de la ultima
folosire (`JWT_REFRESH_TTL_DAYS`).

| Metodă | Cale | Ce face |
|---|---|---|
| POST | `/auth/refresh` | `{"refreshToken": "…"}` → `AuthTokens` noi (public; nu cere token de acces) |
| POST | `/auth/logout` | încheie sesiunea curentă („Deconectează-mă”), `204` |

- **Rotirea**: la fiecare `/auth/refresh` se emite un `refreshToken` nou, iar cel trimis nu mai este valabil.
  Frontend-ul păstrează mereu ultimul token primit.
- **Refolosirea** unui token deja rotit înseamnă că a fost copiat: sesiunea se încheie pentru toată lumea
  (`401 REFRESH_TOKEN_REUSED`), inclusiv token-ul nou și token-ul de acces. De aceea două reînnoiri simultane cu
  același token (de exemplu din două taburi) încheie sesiunea: frontend-ul face o singură reînnoire o dată.
- Token necunoscut, expirat sau al unei sesiuni încheiate → `401 INVALID_REFRESH_TOKEN`; cont suspendat → `403
  ACCOUNT_SUSPENDED` (și sesiunea se încheie). Corpul are doar `refreshToken` (1–256 caractere), altfel `400`.
- **Deconectarea** încheie doar sesiunea curentă (celelalte dispozitive rămân conectate). După ea, token-ul de
  reînnoire primește `401`, iar token-ul de acces al sesiunii `401 SESSION_ENDED`, chiar dacă nu a expirat.
- **Suspendarea** unui cont (secțiunea 9.7) încheie toate sesiunile lui; după reactivare, utilizatorul se
  autentifică din nou.
- Un utilizator are cel mult 10 sesiuni active; la a 11-a se încheie cea folosită cel mai demult. Sesiunile
  încheiate sau expirate de peste 30 de zile sunt șterse de procesul din fundal.
- Răspunsurile cu token-uri au `Cache-Control: no-store`.

Setări opționale în `.env`: `SSO_MODE`, `SSO_REDIRECT_URI` (implicit callback-ul backend-ului; pentru frontend,
ruta lui care apelează `/auth/sso/callback`), `JWT_ACCESS_TTL_MINUTES`, `JWT_REFRESH_TTL_DAYS`.

### Protejarea endpoint-urilor după rol (KAN-21)

Fiecare cerere trece prin `get_current_user` (`app/routers/dependencies.py`), care verifică JWT-ul:

| Situație | Răspuns |
|---|---|
| fără antet `Authorization`, schemă diferită de `Bearer`, token alterat, expirat, semnat cu altă cheie, de alt tip (ex. `state`-ul SSO) sau al unui utilizator care nu mai există | `401 UNAUTHENTICATED` (cu antetul `WWW-Authenticate: Bearer`) |
| token al unei sesiuni încheiate (deconectare, token de reînnoire refolosit; după suspendare și reactivare) | `401 SESSION_ENDED` |
| cont suspendat de un administrator | `403 ACCOUNT_SUSPENDED` (imediat, chiar și cu un token emis înainte) |
| token valid, dar rolul nu are voie | `403 FORBIDDEN` |
| token valid și rol permis | cererea se execută |

- **Rolul se citește din baza de date**, nu din token: un token care pretinde `administrator` nu dă drepturi unui
  student, iar un administrator retrogradat pierde accesul imediat.
- **`/admin/*` este doar pentru administratori.** Garda (`require_admin`) este pusă pe routerul `/admin`
  (`app/routers/admin_router.py`), deci orice endpoint de administrare adăugat acolo este protejat automat. O cale
  `/admin/...` inexistentă răspunde `401` fără token, `403` unui ne-administrator (nu aflăm ce există) și `404` unui
  administrator.
- **Alte reguli pe rol**: `Depends(require_roles(UserRole.PROFESSOR, UserRole.ADMINISTRATOR))`.
- **Endpoint-urile publice** sunt doar `/health`, `/auth/sso/login`, `/auth/sso/callback`, `/auth/register`,
  `/auth/login`, `/auth/refresh`, `/sports`, `/amenities` și `/rules`.
  `tests/test_authorization.py` parcurge toate rutele din Swagger și pică dacă una nouă rămâne neprotejată.

### Profilul utilizatorului

| Metodă | Cale | Ce face |
|---|---|---|
| GET | `/users/me` | profilul utilizatorului curent |
| PATCH | `/users/me` | schimbă `firstName` și / sau `lastName` (rolul și e-mailul nu se schimbă) |
| GET | `/users/me/quota?month=YYYY-MM` | rezervările lunii la preț redus (`Quota`, cu `nextPriceTier`) |
| GET / PUT | `/users/me/notification-preferences` | preferințele de notificare (secțiunea 7) |

## 3. Facilități și disponibilitate

| Metodă | Cale | Ce face |
|---|---|---|
| GET | `/facilities?q=&sport=&amenities=&date=&includeUnavailable=&page=&pageSize=` | catalogul, cu filtre, starea curentă, prețurile (`pricing`), media evaluărilor (`rating`) și „următorul interval liber” |
| GET | `/facilities/{id}` | o facilitate, în aceeași formă ca în catalog; una dezactivată are `status=closed`, una inexistentă → `404` |
| GET | `/facilities/{id}/availability?from=&to=` | calendarul pe zile și ore (`free`, `booked`, `university_course`, `university_event`, `maintenance`, `past`, `closed`); implicit 7 zile de azi, maximum 14 |
| GET | `/facilities/{id}/next-free-slots?limit=5` | următoarele intervale pe care utilizatorul curent le poate rezerva, în următoarele 14 zile (KAN-27); `limit` 1–20 |
| GET | `/facilities/{id}/ratings?page=&pageSize=` | media și evaluările facilității, fără numele autorilor (KAN-108) |

Calendarul arată, pentru fiecare interval, `capacity`, `freeSpots`, `waitlistAvailable` și `waitlistCount`.

### Filtrele și regulamentul (publice)

| Metodă | Cale | Ce face |
|---|---|---|
| GET | `/sports` | sporturile (`[{code, label}]`), pentru filtrul din catalog |
| GET | `/amenities` | dotările (`[{code, label}]`) |
| GET | `/rules` | regulamentul din „Ajutor și regulament”: `version`, `rules` (`code`, `title`, `description`) și `parameters` |

Nu cer autentificare și pot fi păstrate de browser o oră (`Cache-Control: public, max-age=3600`). Codurile și
etichetele sunt în `app/services/facility_catalog.py`. Textele regulilor (`app/services/rules_service.py`) folosesc
valorile din configurare (durata intervalului, rezervările la preț redus, timpul pentru plată, anularea, reminderul,
oferta din lista de așteptare), care apar și în `parameters`: `slotDurationMinutes`, `monthlyIncludedBookings`,
`paymentTimeoutMinutes`, `currency`, `minCancellationNoticeHours`, `reminderLeadHours`, `timezone`.

## 4. Rezervări

| Metodă | Cale | Ce face |
|---|---|---|
| GET | `/bookings/price-quote?facilityId=&startTime=` | prețul unei rezervări pentru utilizatorul curent (`PriceQuote`) |
| POST | `/bookings` | creează o rezervare (201, antet `Location`); acceptă `expectedPrice` |
| GET | `/bookings?scope=upcoming\|history\|all&status=&facilityId=&page=&pageSize=` | rezervările mele |
| GET | `/bookings/{id}` | detaliile unei rezervări |
| PATCH | `/bookings/{id}` | mută rezervarea în alt interval |
| POST | `/bookings/{id}/cancel` | anulează rezervarea (rămâne în istoric): `{booking, quotaRestored, waitlistNotified, refund}` |
| POST | `/bookings/{id}/release-early` | eliberează anticipat restul unei rezervări în desfășurare (KAN-40) |
| GET | `/bookings/quick-cancel/{token}` | linkul rapid din reminder: `{booking, canCancel, reasonIfNot}` (pasul de confirmare) |
| POST | `/bookings/quick-cancel/{token}` | confirmă anularea prin linkul rapid (același răspuns ca `/cancel`) |
| GET / PUT / DELETE | `/bookings/{id}/rating` | evaluarea facilității după rezervare (KAN-108, secțiunea 8) |

```json
POST /v1/bookings
{ "facilityId": 3, "startTime": "2030-01-08T10:00:00+02:00", "endTime": "2030-01-08T11:00:00+02:00" }
```

### Reguli de rezervare

- exact 60 de minute, începând la oră fixă, în programul facilității;
- nu se rezervă în trecut;
- o facilitate acceptă cel mult `capacity` rezervări simultane (ex. Bazin = 4 culoare); regula este garantată și de
  baza de date (KAN-14, vezi [docs/baza-de-date.md](baza-de-date.md));
- intervalele blocate (curs, eveniment, mentenanță) nu pot fi rezervate;
- anularea și mutarea se fac cu cel puțin 2 ore înainte (o rezervare neplătită se poate anula oricând);
- studenții și cadrele didactice au 4 rezervări pe lună la preț redus, apoi preț întreg; publicul extern plătește
  mereu prețul întreg (secțiunea 5).

### Anularea rapidă din reminder

„Nu mai poți ajunge? Eliberează locul aici.” Reminderul din aplicație are butonul `quick_cancel` (secțiunea 7), cu
`href` = `/bookings/quick-cancel/{token}`.

- Token-ul este un JWT cu cheia lui proprie, legat de utilizator și de rezervare, și **expiră la începutul
  rezervării** (`410 LINK_EXPIRED`). Nu se păstrează în baza de date.
- Ambele endpoint-uri cer și autentificarea: un link copiat nu ajunge. Token-ul altui utilizator, alterat sau al
  unei rezervări inexistente → `404`.
- `GET` nu schimbă nimic: arată rezervarea și dacă mai poate fi anulată; dacă nu, `reasonIfNot` este codul pe care
  l-ar da anularea (`CANCELLATION_WINDOW_EXPIRED`, `BOOKING_NOT_CANCELLABLE_IN_STATE`).
- `POST` face exact ce face `POST /bookings/{id}/cancel`: cu cel puțin 2 ore înainte (`422
  CANCELLATION_WINDOW_EXPIRED`), rambursare integrală, anunțul anulării, oferta pentru lista de așteptare. A doua
  confirmare → `409 BOOKING_NOT_CANCELLABLE_IN_STATE`.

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

## 5. Plăți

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

## 6. Lista de așteptare

| Metodă | Cale | Ce face |
|---|---|---|
| GET | `/waitlist?status=` | intrările mele (cu `position`) |
| POST | `/waitlist` | intră pe lista unui interval ocupat (201); `replaceBookingId` opțional = mutare |
| GET | `/waitlist/{id}` | detaliile unei intrări |
| DELETE | `/waitlist/{id}` | ieși de pe listă (204); dacă aveai o ofertă, trece la următorul |
| POST | `/waitlist/{id}/accept` | acceptă oferta: rezervarea nouă o înlocuiește pe cea veche (200, `Booking`) |
| POST | `/waitlist/{id}/decline` | refuză oferta („Păstrez ora”); oferta trece la următorul (204) |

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

## 7. Notificări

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
  `campus_incidents` (activități USV, mentenanță, incidente, redeschideri, sesizări). Tabul, `read` și `category` se combină;
  o combinație imposibilă întoarce o listă goală.
- Fiecare notificare are `priority` (`urgent` doar pentru incidentele urgente), `read` / `readAt`, `deliveredVia`
  (`in_app` plus canalele externe pe care a fost trimisă cu succes, ex. `email`) și `related` (rezervarea,
  facilitatea, intrarea din lista de așteptare, incidentul).
- `action`: pentru o ofertă din lista de așteptare încă deschisă – `accept_waitlist_offer` („Solicită mutarea la
  HH:MM” / „Rezervă intervalul de la HH:MM”, `href` = `/waitlist/{id}/accept`), împreună cu `offer` (intervalul
  actual, cel oferit, `replacesNotAdds`, `offerExpiresAt`); pentru un reminder, cât timp rezervarea se mai poate
  anula (cu cel puțin 2 ore înainte) – `quick_cancel` („Nu mai poți ajunge? Eliberează locul”, `href` =
  `/bookings/quick-cancel/{token}`, secțiunea 4); pentru o rezervare confirmată care nu s-a încheiat –
  `open_booking` („Vezi rezervarea”, `href` = `/bookings/{id}`); la notificările administratorilor –
  `open_admin_page` (`href` = pagina din zona de administrare a frontendului, vezi 9.9); altfel `null`.
- O notificare deja citită își păstrează momentul primei citiri; `read-all` atinge doar notificările utilizatorului.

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

Configurarea serverului de e-mail și testarea locală cu Mailpit: [docs/operare.md](operare.md#e-mail).

## 8. Evaluări și sesizări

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

## 9. Administrare

Toate endpoint-urile de mai jos sunt sub `/admin` și sunt **doar pentru administratori** (secțiunea 2).

| Zonă | Endpoint-uri | Detalii |
|---|---|---|
| Facilități | `/admin/facilities` | [9.1](#91-administrarea-facilităților-kan-82) |
| Activități USV și orar | `/admin/activities`, `/admin/activities/import`, `/admin/schedule` | [9.2](#92-activitățile-universității-kan-55) – [9.4](#94-orarul-universitar-al-zilei-kan-79) |
| Închideri de mentenanță | `/admin/incidents` | [9.5](#95-închiderea-de-mentenanță-kan-56-kan-57-kan-58-kan-78) |
| Rezervări și lista de așteptare | `/admin/bookings`, `/admin/waitlist` | [9.6](#96-rezervările-campusului-și-lista-de-așteptare-kan-80) |
| Utilizatori | `/admin/users` | [9.7](#97-utilizatori-și-suspendarea-accesului-kan-81) |
| Plăți | `/admin/payments` | [9.8](#98-plăți) |
| Rapoarte | `/admin/reports`, `/admin/me/preferences` | [9.9](#99-rapoarte-și-preferințele-administratorului-kan-83) – [9.11](#911-raportul-lunar-pe-e-mail-kan-113) |
| Livrarea notificărilor | `/admin/notification-deliveries` | [9.12](#912-livrarea-notificărilor-și-reîncercarea-kan-84) |
| Sesizări | `/admin/facility-reports` | [secțiunea 8](#sesizări-de-la-utilizatori-kan-109) |
| Jurnal de acțiuni | `/admin/audit-log` | [9.13](#913-jurnalul-de-acțiuni-kan-59) |

### 9.1 Administrarea facilităților (KAN-82)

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
- **Programul** este al fiecărei facilități și se aplică la rezervări,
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

### 9.2 Activitățile universității (KAN-55)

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
  `resolveConflicts=true`, rezervările sunt anulate (`cancelledBy = university_activity`, motivul în `cancelReason`),
  plățile se rambursează integral, iar fiecare titular primește o notificare (categoria `university_activity`). Rezervările trecute nu se ating;
- o activitate **începută** își poate schimba doar detaliile și ora de sfârșit (facilitatea, prima apariție și repetarea
  rămân → altfel `422 ACTIVITY_ALREADY_STARTED`); o activitate anulată nu se mai editează (`409 ACTIVITY_CANCELLED`);
- la anulare, apariția în desfășurare rămâne; fără apariții viitoare → `409 ACTIVITY_ALREADY_ENDED`. Când nu mai rămâne
  nicio apariție viitoare, activitatea devine `cancelled`. O apariție anulată individual rămâne anulată și după o editare;
- facilitatea este blocată (`SELECT … FOR UPDATE`) pe durata verificării, ca o rezervare simultană să nu se strecoare;
- jurnal (KAN-59): `activity_created`, `activity_updated`, `activity_cancelled`, plus `booking_cancelled` și
  `notification_sent` pentru fiecare rezervare anulată – totul în aceeași tranzacție.

### 9.3 Importul orarului universitar din CSV (KAN-106)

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

### 9.4 Orarul universitar al zilei (KAN-79)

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

### 9.5 Închiderea de mentenanță (KAN-56, KAN-57, KAN-58, KAN-78)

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
   `cancelReason`), plățile se rambursează integral, iar rezervările la preț redus se restituie. Locurile eliberate **nu** se oferă listei de așteptare;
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

Livrarea pe canalele alese trece prin coada de reîncercare (`/admin/notification-deliveries`, KAN-84); e-mailul se
trimite real cu `EMAIL_MODE=smtp` (KAN-49), SMS și push sunt simulate.

### 9.6 Rezervările campusului și lista de așteptare (KAN-80)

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
- Cota lunară (`Quota`): câte dintre cele 4 rezervări ale lunii la preț redus a folosit titularul (secțiunea 5).
  Filtrul `paymentStatus` și câmpurile `priceTier`, `price`, `payment` arată plata fiecărei rezervări.
- Anularea administrativă: rezervarea trebuie să fie activă și neîncheiată (una în desfășurare se poate anula) →
  altfel `409 BOOKING_NOT_ACTIVE`; regula „cu 2 ore înainte” nu se aplică. Într-o singură tranzacție: rezervarea
  devine `cancelled` (`cancelledBy = administrator`, motivul în `cancelReason`), titularul primește o notificare
  (`cancellation`) cu motivul, plata se rambursează integral, locul se oferă listei de așteptare, iar jurnalul
  primește `booking_cancelled` (autor: administratorul), `quota_refunded` (studenți) și `notification_sent`.

### 9.7 Utilizatori și suspendarea accesului (KAN-81)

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
  `403 ACCOUNT_SUSPENDED`, la fel și autentificarea SSO. Toate sesiunile contului se încheie, deci după reactivare
  utilizatorul se autentifică din nou (secțiunea 2). Rezervările existente se păstrează; un cont suspendat este
  sărit la ofertele din lista de așteptare.
- Reguli: conturile de administrator nu se pot suspenda (`409 ADMIN_ACCESS_PROTECTED`); un cont neconfirmat nu
  se poate activa sau suspenda de aici (`409 ACCOUNT_UNVERIFIED` – activarea ar ocoli confirmarea e-mailului);
  aceeași stare din nou → `409 ACCESS_UNCHANGED`. Rolul contului nu se schimbă.
- Jurnalul primește `user_access_changed` („Acces suspendat” / „Acces reactivat”, cu motivul) și
  `user_profile_viewed` („Profil consultat”), ambele cu referința `U-{id}`. Consultarea aceluiași profil de
  către același administrator se înregistrează cel mult o dată la 10 minute.
- La fiecare autentificare reușită se salvează `last_login_at`.

### 9.8 Plăți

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

### 9.9 Rapoarte și preferințele administratorului (KAN-83)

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
- Preferințele: doar `inAppNotifications` (implicit `true` până la prima salvare) – dacă administratorul primește
  notificările din clopoțel (mai jos). `PUT` îl cere, doar `true` / `false`; câmpurile necunoscute → `400`, inclusiv
  vechile opțiuni pe e-mail `emailIncidentsAndCancellations` și `dailyActivityReport` (scoase în migrarea `0005`).
  Fiecare administrator vede și schimbă doar preferințele lui (id-ul vine din token). O schimbare se scrie în jurnal
  (`preferences_updated`, referința `U-{id}`); aceleași valori nu se mai scriu. Raportul lunar (9.11) se trimite
  tuturor administratorilor, indiferent de preferințe.
- **Clopoțelul administratorilor** (doar în aplicație, nimic pe e-mail / SMS / push): administratorii activi cu
  `inAppNotifications = true` primesc o notificare când un utilizator trimite o sesizare nouă (categoria
  `facility_report_new`, „Sesizare nouă: {facilitate}”) și când o alertă către un utilizator trece în `failed` după
  toate reîncercările (`delivery_failed`, o singură dată, ca intrarea „Notificare eșuată” din jurnal). Se citesc cu
  aceleași rute `/notifications` ca utilizatorii; `action` este `open_admin_page`, cu `href` = pagina din frontend
  (`/admin/sesizari?stare=noi`, respectiv `/admin/jurnal`). Aceste două categorii nu apar în matricea din
  `/users/me/notification-preferences`. Logica este în `app/services/admin_notifications.py`.

### 9.10 Gradul de ocupare pe facilități și intervale (KAN-112)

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

### 9.11 Raportul lunar pe e-mail (KAN-113)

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

### 9.12 Livrarea notificărilor și reîncercarea (KAN-84)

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
  SMTP când `EMAIL_MODE=smtp` (vezi secțiunea 7), altfel este și el simulat. Pentru o demonstrație a cozii, pune în `.env`
  `NOTIFICATION_SIMULATED_FAILURES=["email"]`: livrările pe e-mail eșuează până scoți setarea. Alte setări:
  `NOTIFICATION_MAX_ATTEMPTS` (implicit 5), `NOTIFICATION_WORKER_ENABLED` (implicit `true`; în teste `false`),
  `NOTIFICATION_WORKER_INTERVAL_SECONDS` (implicit 15).

### 9.13 Jurnalul de acțiuni (KAN-59)

Fiecare acțiune se salvează cu **cine** (`actor`: id, nume, rol; `null` = sistemul), **ce** (`type`, `title`,
`description`, `result`, `reference` – ex. codul rezervării) și **când** (`occurredAt`, ora locală cu offset).

- `GET /admin/audit-log` – doar administratori. Filtre opționale: `date` (ziua, ora locală), `type`
  (`AuditEventType`), `facilityId`, `actorId`; paginare `page` / `pageSize` (max. 100). Cele mai noi primele.
- `GET /admin/audit-log/export?date=YYYY-MM-DD` – CSV pentru Excel (UTF-8 cu BOM, separator `;`), cel mult
  10 000 de rânduri, cu `Cache-Control: no-store`. Celulele care încep cu `=`, `+`, `-`, `@` primesc un `'`
  în față (Excel nu le execută ca formule). `format=xlsx` din Swagger nu este implementat încă (400).

Ce se înregistrează (lista completă a tipurilor este `AuditEventType` din `app/models/enums.py`):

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
| activitate USV adăugată / modificată / anulată (inclusiv din import CSV) | `activity_created`, `activity_updated`, `activity_cancelled` | administratorul |
| plată încasată / refuzată / rambursată | `payment_succeeded`, `payment_failed`, `payment_refunded` | titularul sau administratorul |
| eliberare anticipată | `booking_released_early` | titularul sau administratorul |
| livrare eșuată / reîncercată | `notification_failed`, `notification_retried` | sistemul / administratorul |
| sesizare actualizată (`PATCH /admin/facility-reports/{id}`) | `report_status_changed` | administratorul |

Garanții:

- intrarea se scrie **în aceeași tranzacție** cu acțiunea (`AuditService.record()` nu face commit): o acțiune
  eșuată nu lasă urme, iar dacă jurnalul nu poate fi scris, acțiunea este anulată;
- jurnalul nu poate fi modificat sau șters (trigger în DB, KAN-13);
- un endpoint nou își scrie acțiunea cu `AuditService(db).record(tip, titlu, actor_id=..., ...)`, înainte de commit.
## 10. Coduri de eroare

Orice eroare are forma RFC 7807:

```json
{ "type": "about:blank", "title": "Conflict", "status": 409, "code": "SLOT_ALREADY_BOOKED",
  "detail": "Intervalul este deja rezervat.", "instance": "/v1/bookings", "extensions": { "waitlistAvailable": true } }
```

`detail` este textul în română pentru utilizator; `code` este stabil și se folosește în cod (frontend, teste).
Erorile de validare (400) au și `errors`: `[{ "field": "startTime", "message": "..." }]`.

| Status | Coduri |
|---|---|
| 400 – Bad Request – date invalide | `INVALID_PRICING`, `INVALID_REDIRECT`, `INVALID_SSO_REQUEST`, `INVALID_SSO_STATE`, `VALIDATION_ERROR` |
| 401 – Unauthorized – fără autentificare validă | `INVALID_CREDENTIALS`, `INVALID_REFRESH_TOKEN`, `REFRESH_TOKEN_REUSED`, `SESSION_ENDED`, `SSO_AUTHENTICATION_FAILED`, `UNAUTHENTICATED` |
| 402 – Payment Required – card refuzat | `PAYMENT_DECLINED` |
| 403 – Forbidden – fără drept de acces | `ACCOUNT_CONFLICT`, `ACCOUNT_DISABLED`, `ACCOUNT_NOT_ELIGIBLE`, `ACCOUNT_SUSPENDED`, `EXTERNAL_ACCOUNT`, `FORBIDDEN` |
| 404 – Not Found | `NOTIFICATION_NOT_FOUND`, `NOT_FOUND`, `PHOTO_NOT_FOUND`, `RATING_NOT_FOUND` |
| 409 – Conflict – starea resursei nu permite acțiunea | `ACCESS_UNCHANGED`, `ACCOUNT_UNVERIFIED`, `ACTIVITY_ALREADY_ENDED`, `ACTIVITY_CANCELLED`, `ACTIVITY_CONFLICTS_WITH_BOOKINGS`, `ACTIVITY_OVERLAPS_ACTIVITY`, `ADMIN_ACCESS_PROTECTED`, `ALREADY_DELIVERED`, `ALREADY_ON_WAITLIST`, `BOOKING_ALREADY_RELEASED`, `BOOKING_CANCELLED`, `BOOKING_NOT_ACTIVE`, `BOOKING_NOT_CANCELLABLE_IN_STATE`, `BOOKING_NOT_FINISHED`, `BOOKING_NOT_PAID`, `EMAIL_ALREADY_REGISTERED`, `FACILITY_ALREADY_INACTIVE`, `FACILITY_CAPACITY_CONFLICT`, `FACILITY_HAS_FUTURE_BOOKINGS`, `FACILITY_HOURS_CONFLICT`, `FACILITY_NAME_TAKEN`, `FACILITY_UNDER_MAINTENANCE`, `IMPACT_CHANGED_REVIEW_REQUIRED`, `INCIDENT_NOT_ACTIVE`, `INCIDENT_OVERLAP`, `INVALID_BOOKING_STATE`, `INVALID_STATUS_TRANSITION`, `NO_ACTIVE_OFFER`, `OFFER_EXPIRED`, `PAYMENT_ALREADY_COMPLETED`, `PAYMENT_EXPIRED`, `PAYMENT_NOT_COMPLETED`, `PAYMENT_NOT_REFUNDABLE`, `PRICE_CHANGED`, `REPORT_NOT_EDITABLE`, `REPORT_STATUS_UNCHANGED`, `SLOT_ALREADY_BOOKED`, `SLOT_BLOCKED_BY_UNIVERSITY_ACTIVITY`, `SLOT_IS_FREE_BOOK_DIRECTLY`, `SLOT_NO_LONGER_AVAILABLE`, `USER_ALREADY_BOOKED`, `WAITLIST_NOT_AVAILABLE_FOR_BLOCKED_SLOT` |
| 410 – Gone – link expirat | `LINK_EXPIRED` |
| 413 – Payload Too Large – fișier prea mare | `FILE_TOO_LARGE`, `PHOTO_TOO_LARGE` |
| 422 – Unprocessable Entity – încalcă o regulă de business | `ACTIVITY_ALREADY_STARTED`, `BOOKING_NOT_IN_PROGRESS`, `CANCELLATION_WINDOW_EXPIRED`, `CHANNEL_UNAVAILABLE`, `CONFIRMATION_REQUIRED`, `DUPLICATE_CATEGORY`, `EMPTY_FILE`, `IMPORT_HAS_ERRORS`, `INVALID_BOOKING`, `INVALID_CSV_HEADER`, `INVALID_PHOTO`, `INVALID_RECURRENCE`, `INVALID_TIME_RANGE`, `IN_APP_REQUIRED`, `MODIFICATION_WINDOW_EXPIRED`, `OUTSIDE_OPENING_HOURS`, `SAFETY_CONFIRMATION_REQUIRED`, `SLOT_IN_THE_PAST`, `TOO_MANY_ROWS`, `URGENT_CHANNEL_REQUIRED` |
| 429 – Too Many Requests – limită depășită | `LOGIN_LOCKED`, `PAYMENT_ATTEMPTS_EXCEEDED`, `REPORT_LIMIT_REACHED` |
| 500 – Internal Server Error – eroare neprevăzută | `INTERNAL_ERROR` |
| 501 – Not Implemented | `SSO_NOT_CONFIGURED` |
| 503 – Service Unavailable – serviciu extern indisponibil | `EMAIL_NOT_SENT` |

## 11. Diferențe față de contractul Swagger

Contractul inițial este `campus_sports_api_final.yaml` (în proiectul de frontend: `src/campus_sports_api_final.json`).
Backend-ul îl respectă; diferențele sunt doar adăugiri sau lucruri încă neimplementate.

**Endpoint-uri în plus** (funcționalități adăugate după contract):

| Zonă | Endpoint-uri |
|---|---|
| Autentificare | `POST /auth/register`, `POST /auth/login` (contul USV cu e-mail și parolă, pentru pagina „Cont USV” din frontend) |
| Plăți | `GET /bookings/price-quote`, `/payments` (listă, detalii, `confirm`, `receipt`), `/admin/payments` (listă, detalii, export, `refund`) |
| Rezervări | `PATCH /bookings/{id}` (mutarea într-un alt interval) |
| Evaluări (KAN-108) | `GET` / `PUT` / `DELETE /bookings/{id}/rating`, `GET /facilities/{id}/ratings` |
| Sesizări (KAN-109) | `/facility-reports` (+ `/photo`), `/admin/facility-reports` |
| Rapoarte | `GET /admin/reports/occupancy` (KAN-112), `GET /admin/reports/monthly`, `POST /admin/reports/monthly/send-now` (KAN-113) |
| Activități USV | `POST /admin/activities/import/preview`, `POST /admin/activities/import` (KAN-106) |

**Din contract, neimplementate**: `/auth/external/*` (contul pentru public extern, KAN-20) și
`/users/me/push-devices` (înregistrarea dispozitivelor pentru notificări push, care nu sunt folosite în proiect).

**Alte diferențe**:

- Id-urile sunt numere întregi (contractul folosește UUID).
- Facilitatea are în plus `type`, `capacity` și `rating`; intervalele din calendar au `capacity` și `freeSpots`.
  Codurile și etichetele sporturilor și dotărilor sunt în `app/services/facility_catalog.py`. O facilitate
  dezactivată nu se poate reactiva din API (contractul nu are un endpoint pentru asta).
- Statusurile rezervării în baza de date sunt `confirmed`, `cancelled`, `completed`; API-ul arată în plus
  `pending_payment` (rezervare confirmată, dar încă neplătită). O rezervare cu `replacedBookingId` este o mutare.
- Lista de așteptare nu are statusul intermediar `awaiting_transfer`: acceptarea se face într-o singură tranzacție.
- `GET /users/me` nu are `faculty`, `department`, `campus`, `mobileNumber` (nu există în baza de date).
- Răspunsul `GET /auth/sso/callback` are în plus `redirectTo` (ruta cerută la autentificare).
- `GET /rules` are reguli și pentru plată și lista de așteptare; `reminderLeadHours` este 2 (setarea
  `REMINDER_LEAD_MINUTES`), nu 24 ca în exemplul din contract.
- Tipuri noi în `AuditEventType` și `NotificationCategory` (ex. `facility_created`, `report_status_changed`,
  `report_update`, `facility_report_new`, `delivery_failed`): contractul are doar valorile inițiale.
- `AdminPreferences` are doar `inAppNotifications`: opțiunile pe e-mail din contract (`emailIncidentsAndCancellations`,
  `dailyActivityReport`) au fost scoase, pentru că administratorii primesc doar notificări în aplicație.
