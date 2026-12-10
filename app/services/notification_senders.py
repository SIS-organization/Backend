"""Trimiterea efectivă a unei alerte pe un canal extern (SMS / e-mail / push).

Furnizorii reali (gateway SMS, server SMTP, serviciu push) nu sunt încă integrați,
așa că `SimulatedSender` doar simulează trimiterea: reușește pe toate canalele, cu
excepția celor puse în `NOTIFICATION_SIMULATED_FAILURES` (ex. `["email"]`), unde
ridică `DeliveryError` – util pentru a demonstra coada de reîncercare.

Un furnizor real se adaugă implementând aceeași metodă `send` și întorcându-l din
`get_sender()`; restul codului (coada, reîncercările, jurnalul) rămâne neschimbat.
"""

from typing import Protocol

from app.core.config import get_settings
from app.models import NotificationDelivery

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


def get_sender() -> Sender:
    """Furnizorul folosit acum (simulat, până la integrarea celor reali)."""
    return SimulatedSender(get_settings().notification_simulated_failures)
