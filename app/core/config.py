"""Configurarea aplicației, citită din variabile de mediu / fișierul .env."""

from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Setările aplicației. Valorile vin din .env (vezi .env.example)."""

    app_name: str = "USV Sport API"
    app_version: str = "0.1.0"
    database_url: str
    cors_origins: list[str] = [
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:3000",
        "http://127.0.0.1:3000",
    ]

    # Regulile de rezervare (pot fi schimbate din .env, fără modificări de cod).
    timezone: str = "Europe/Bucharest"
    # Programul (deschidere / închidere) este al fiecărei facilități, în baza de
    # date (KAN-82); aici rămâne doar durata unui interval.
    slot_minutes: int = 60
    min_cancel_notice_hours: int = 2
    # Cât timp are utilizatorul să răspundă la oferta din lista de așteptare
    # (cel mult până la începutul intervalului).
    waitlist_offer_ttl_minutes: int = 30
    # Rezervările incluse lunar pentru studenți (afișate de administrare; KAN-33
    # le va impune la creare).
    monthly_included_bookings: int = 4

    # Autentificare (JWT). Cheia vine DOAR din .env, nu are valoare implicită:
    # fără ea aplicația nu pornește, ca să nu rulăm vreodată cu o cheie cunoscută.
    jwt_secret: str = Field(min_length=32)
    jwt_access_ttl_minutes: int = 60
    jwt_refresh_ttl_days: int = 7

    # SSO universitar. `mock` = furnizor simulat (dezvoltare / demo, nu producție);
    # `oidc` este rezervat pentru SSO-ul real al universității (încă neconfigurat).
    sso_mode: Literal["mock", "oidc"] = "mock"
    # Adresa la care furnizorul SSO trimite utilizatorul după autentificare
    # (cu `code` și `state`). Pentru frontend: ruta lui, care apoi apelează
    # GET /v1/auth/sso/callback.
    sso_redirect_uri: str = "http://localhost:8000/v1/auth/sso/callback"
    sso_state_ttl_minutes: int = 10

    # Plăți: cât timp e ținut intervalul până la plată și câte încercări de plată
    # (carduri refuzate) are o rezervare.
    payment_timeout_minutes: int = Field(default=15, ge=1, le=120)
    payment_max_attempts: int = Field(default=5, ge=1, le=20)

    # Livrarea alertelor pe SMS / e-mail / push (KAN-84). SMS și push sunt simulate
    # (și e-mailul, cât timp `email_mode` = `simulated`): livrarea reușește, cu
    # excepția canalelor din `notification_simulated_failures` (ex. ["email"]),
    # pentru demonstrații.
    notification_simulated_failures: list[Literal["sms", "email", "push"]] = []
    # Câte încercări automate are o livrare până devine `failed`.
    notification_max_attempts: int = Field(default=5, ge=1, le=20)
    # Procesul din fundal care trimite livrările scadente (dezactivat în teste).
    notification_worker_enabled: bool = True
    notification_worker_interval_seconds: int = Field(default=15, ge=1, le=3600)

    # E-mailurile către utilizatori (KAN-49): confirmare, anulare, reminder.
    # `simulated` = nu pleacă nimic (implicit; teste și cine nu are server SMTP);
    # `smtp` = trimitere reală prin serverul de mai jos (ex. Mailpit pe localhost).
    email_mode: Literal["simulated", "smtp"] = "simulated"
    smtp_host: str = "localhost"
    smtp_port: int = Field(default=1025, ge=1, le=65535)
    # `none` = conexiune necriptată (doar pentru un server local, ca Mailpit);
    # `starttls` (de obicei portul 587) și `ssl` (de obicei 465) pentru servere reale.
    smtp_security: Literal["none", "starttls", "ssl"] = "none"
    # Contul serverului SMTP; gol = fără autentificare (Mailpit). Parola stă DOAR
    # în .env și nu apare în loguri sau în mesajele de eroare.
    smtp_username: str | None = None
    smtp_password: SecretStr | None = None
    smtp_timeout_seconds: int = Field(default=10, ge=1, le=120)
    # Expeditorul afișat în e-mailuri.
    email_from: str = "USV Sport <no-reply@usv-sport.local>"
    # Adresa aplicației (frontend), pentru linkul din e-mailuri.
    frontend_url: str = "http://localhost:5173"
    # Cu cât timp înainte de începutul rezervării pleacă reminderul.
    reminder_lead_minutes: int = Field(default=120, ge=5, le=7 * 24 * 60)

    # Loguri și monitorizare (KAN-92). `json` = un obiect JSON pe rând (pentru
    # producție / Docker); `text` = rânduri lizibile (comod în PyCharm).
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    log_format: Literal["json", "text"] = "json"
    # Adresa proiectului Sentry (sentry.io); goală = fără monitorizare externă.
    # Stă DOAR în .env.
    sentry_dsn: SecretStr | None = None
    # Mediul afișat în Sentry (development / staging / production).
    sentry_environment: str = "development"

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")


@lru_cache
def get_settings() -> Settings:
    """Returnează setările (create o singură dată)."""
    return Settings()
