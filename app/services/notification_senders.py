"""Trimiterea efectivă a unei alerte pe un canal extern (SMS / e-mail / push).

- `SimulatedSender` doar simulează trimiterea: reușește pe toate canalele, cu
  excepția celor puse în `NOTIFICATION_SIMULATED_FAILURES` (ex. `["email"]`), unde
  ridică `DeliveryError` – util pentru a demonstra coada de reîncercare.
- `SmtpSender` (KAN-49) trimite e-mailuri reale printr-un server SMTP (în
  dezvoltare: Mailpit pe localhost). Este folosit doar pentru canalul `email` și
  doar când `EMAIL_MODE=smtp`; SMS și push rămân simulate.

Restul codului (coada, reîncercările, jurnalul) nu știe ce furnizor este folosit:
fiecare are aceeași metodă `send`, iar `get_sender()` îl alege din configurare.
"""

import smtplib
import ssl
from email.message import EmailMessage
from typing import Protocol

from app.core.config import Settings, get_settings
from app.models import NotificationDelivery
from app.services.email_templates import build_email

# Numele canalelor, ca în interfață (în mesajele de eroare și în jurnal).
CHANNEL_LABEL = {"sms": "SMS", "email": "E-mail", "push": "Push"}


class DeliveryError(Exception):
    """Furnizorul nu a acceptat mesajul. Textul este afișat administratorului,
    deci nu trebuie să conțină date sensibile (chei, adrese interne, parole)."""


class Sender(Protocol):
    def send(self, delivery: NotificationDelivery) -> None:
        """Trimite notificarea livrării pe canalul ei; `DeliveryError` la eșec."""
        ...


class SimulatedSender:
    """Trimitere simulată (dezvoltare / demonstrație)."""

    def __init__(self, failing_channels: list[str]) -> None:
        self.failing_channels = set(failing_channels)

    def send(self, delivery: NotificationDelivery) -> None:
        """Reușește, cu excepția canalelor configurate să eșueze."""
        if delivery.channel in self.failing_channels:
            label = CHANNEL_LABEL.get(delivery.channel, delivery.channel)
            raise DeliveryError(f"Serverul de {label} nu a răspuns la timp.")


class SmtpSender:
    """E-mail real, prin serverul SMTP din configurare (KAN-49).

    Câte o conexiune pe mesaj: livrările sunt puține și rare, iar o conexiune
    căzută între două runde nu poate bloca trimiterea. Erorile serverului devin
    `DeliveryError` cu un text scurt, fără adresa serverului sau cont: livrarea
    trece în coada de reîncercare, iar administratorul vede doar ce s-a întâmplat.
    """

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def send(self, delivery: NotificationDelivery) -> None:
        """Construiește e-mailul notificării și îl trimite destinatarului."""
        user = delivery.notification.user
        if user is None or not (user.email or "").strip():
            raise DeliveryError("Destinatarul nu are o adresă de e-mail.")
        self.send_message(build_email(delivery.notification, user, self.settings))

    def send_message(self, message: EmailMessage) -> None:
        """Trimite un e-mail gata construit (folosit și de raportul lunar, KAN-113)."""
        try:
            with self._connect() as smtp:
                if self.settings.smtp_username:
                    password = self.settings.smtp_password
                    smtp.login(
                        self.settings.smtp_username,
                        password.get_secret_value() if password else "",
                    )
                smtp.send_message(message)
        except smtplib.SMTPAuthenticationError as error:
            raise DeliveryError(
                "Serverul de e-mail a refuzat autentificarea (verifică contul SMTP)."
            ) from error
        except smtplib.SMTPRecipientsRefused as error:
            raise DeliveryError(
                "Serverul de e-mail a refuzat adresa destinatarului."
            ) from error
        except smtplib.SMTPResponseException as error:
            # Doar codul numeric: textul serverului poate conține detalii interne.
            raise DeliveryError(
                f"Serverul de e-mail a respins mesajul (cod {error.smtp_code})."
            ) from error
        except (smtplib.SMTPException, OSError) as error:
            # Server oprit, adresă greșită, timp depășit, certificat invalid etc.
            raise DeliveryError(
                "Serverul de e-mail nu a putut fi contactat."
            ) from error

    def _connect(self) -> smtplib.SMTP:
        """Conexiunea la server, criptată cum cere `SMTP_SECURITY`.

        Cu `ssl` și `starttls` certificatul serverului este verificat (contextul
        implicit), ca parola să nu poată fi interceptată de un server fals.
        """
        host, port = self.settings.smtp_host, self.settings.smtp_port
        timeout = self.settings.smtp_timeout_seconds
        if self.settings.smtp_security == "ssl":
            return smtplib.SMTP_SSL(
                host, port, timeout=timeout, context=ssl.create_default_context()
            )
        smtp = smtplib.SMTP(host, port, timeout=timeout)
        try:
            if self.settings.smtp_security == "starttls":
                smtp.starttls(context=ssl.create_default_context())
        except BaseException:
            smtp.close()
            raise
        return smtp


class ChannelSender:
    """Alege furnizorul după canal: e-mailul prin SMTP, restul simulate."""

    def __init__(self, email: Sender, others: Sender) -> None:
        self.email = email
        self.others = others

    def send(self, delivery: NotificationDelivery) -> None:
        """Trimite prin furnizorul canalului livrării."""
        sender = self.email if delivery.channel == "email" else self.others
        sender.send(delivery)


def send_email(message: EmailMessage) -> bool:
    """Trimite un e-mail care nu ține de o notificare (ex. raportul lunar).

    Întoarce True dacă a plecat prin SMTP și False dacă e-mailurile sunt simulate
    (`EMAIL_MODE=simulated`); `DeliveryError` la eșec (și în simulare, dacă
    `email` este în `NOTIFICATION_SIMULATED_FAILURES`, pentru demonstrații).
    """
    settings = get_settings()
    if settings.email_mode != "smtp":
        if "email" in settings.notification_simulated_failures:
            raise DeliveryError("Serverul de E-mail nu a răspuns la timp.")
        return False
    SmtpSender(settings).send_message(message)
    return True


def get_sender() -> Sender:
    """Furnizorul folosit acum, după configurare (`EMAIL_MODE`)."""
    settings = get_settings()
    simulated = SimulatedSender(settings.notification_simulated_failures)
    if settings.email_mode == "smtp":
        return ChannelSender(email=SmtpSender(settings), others=simulated)
    return simulated
