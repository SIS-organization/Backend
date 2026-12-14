"""Contextul cererii curente (KAN-92): identificatorul cererii și utilizatorul.

Middleware-ul pune un `RequestContext` nou la începutul fiecărei cereri. Obiectul
este același pentru tot codul care servește cererea, inclusiv dependențele rulate
în alt fir de execuție (FastAPI copiază contextul, iar copia indică spre același
obiect), deci `get_current_user` poate completa `user_id`, iar logurile și
monitorizarea îl văd.
"""

from contextvars import ContextVar
from dataclasses import dataclass


@dataclass
class RequestContext:
    """Ce știm despre cererea curentă. Fără date personale: doar id-uri."""

    request_id: str
    method: str
    path: str  # calea, FĂRĂ query string (acolo pot fi coduri sau căutări)
    user_id: int | None = None
    user_role: str | None = None


_current: ContextVar[RequestContext | None] = ContextVar(
    "request_context", default=None
)


def current() -> RequestContext | None:
    """Contextul cererii curente (None în afara unei cereri, ex. în fundal)."""
    return _current.get()


def start(context: RequestContext) -> object:
    """Activează contextul unei cereri; întoarce jetonul pentru `end`."""
    return _current.set(context)


def end(token: object) -> None:
    """Revine la contextul de dinainte de cerere."""
    _current.reset(token)  # type: ignore[arg-type]


def set_user(user_id: int, role: str) -> None:
    """Notează utilizatorul autentificat al cererii curente (dacă există una)."""
    context = _current.get()
    if context is not None:
        context.user_id = user_id
        context.user_role = role
