"""Conținutul e-mailurilor trimise utilizatorilor (KAN-49).

Fiecare e-mail are două variante în același mesaj: text simplu (pentru clienții
de e-mail fără HTML) și HTML. Subiectul este titlul notificării, iar conținutul
este textul ei, deci în aplicație și pe e-mail utilizatorul citește același lucru.

Siguranță: tot ce vine din baza de date (nume, titlu, text, motivul anulării)
este escapat în HTML, iar subiectul nu poate conține rânduri noi (un rând nou
într-un antet ar permite adăugarea de antete străine, ex. alți destinatari).
"""

from email.message import EmailMessage
from email.utils import formataddr, make_msgid, parseaddr
from html import escape

from app.core.config import Settings
from app.models import Notification, NotificationCategory, User

# Ruta din frontend cu rezervările utilizatorului (linkul din e-mail).
BOOKINGS_PATH = "/programari"
# Pagina de rapoarte a administratorului (linkul din raportul lunar, KAN-113).
ADMIN_REPORTS_PATH = "/admin/rapoarte"

# Rândul de deasupra titlului, după categoria notificării.
CATEGORY_LABEL = {
    NotificationCategory.BOOKING_CONFIRMATION: "Rezervare confirmată",
    NotificationCategory.REMINDER: "Reminder",
    NotificationCategory.CANCELLATION: "Rezervare anulată",
    NotificationCategory.WAITLIST_OFFER: "Lista de așteptare",
    NotificationCategory.UNIVERSITY_ACTIVITY: "Activitate USV",
    NotificationCategory.MAINTENANCE: "Mentenanță",
    NotificationCategory.INCIDENT_URGENT: "Incident",
    NotificationCategory.REOPENING: "Redeschidere",
    NotificationCategory.PAYMENT_RECEIPT: "Plată",
    NotificationCategory.PAYMENT_REFUND: "Rambursare",
    NotificationCategory.PAYMENT_EXPIRED: "Plată neefectuată",
    NotificationCategory.REPORT_UPDATE: "Sesizare",
}

_FOOTER = (
    "Mesaj trimis automat de USV Sport. Nu răspunde la acest e-mail; pentru "
    "întrebări folosește aplicația."
)


def _one_line(value: str) -> str:
    """Textul pe un singur rând (fără CR/LF), pentru antete."""
    return " ".join(value.split())


def build_email(
    notification: Notification, user: User, settings: Settings
) -> EmailMessage:
    """E-mailul pentru notificarea dată, adresat utilizatorului."""
    name = _one_line(f"{user.first_name} {user.last_name}")
    title = _one_line(notification.title)
    link = settings.frontend_url.rstrip("/") + BOOKINGS_PATH
    label = CATEGORY_LABEL.get(notification.category, "Notificare")

    message = EmailMessage()
    message["Subject"] = f"USV Sport · {title}"
    message["From"] = settings.email_from
    message["To"] = formataddr((name, user.email.strip()))
    sender_domain = parseaddr(settings.email_from)[1].rpartition("@")[2]
    message["Message-ID"] = make_msgid(domain=sender_domain or None)
    message["Auto-Submitted"] = "auto-generated"  # fără răspunsuri automate

    message.set_content(
        f"Bună, {user.first_name},\n\n"
        f"{notification.title}\n\n"
        f"{notification.body}\n\n"
        f"Vezi rezervările tale: {link}\n\n"
        f"--\n{_FOOTER}\n"
    )
    message.add_alternative(
        _html(label, user.first_name, notification.title, notification.body, link),
        subtype="html",
    )
    return message


# Stilurile inline ale variantei HTML (clienții de e-mail ignoră de obicei foile
# de stil), separate ca liniile șablonului să rămână scurte.
_STYLE_BODY = (
    "margin:0;padding:24px;background:#f3f5f9;font-family:Arial,sans-serif;"
    "color:#1f2937"
)
_STYLE_CARD = "background:#ffffff;border-radius:12px;padding:28px"
_STYLE_LABEL = (
    "margin:0 0 4px;font-size:12px;letter-spacing:.06em;text-transform:uppercase;"
    "color:#1d4ed8"
)
_STYLE_TITLE = "margin:0 0 16px;font-size:20px;line-height:1.3"
_STYLE_BUTTON = (
    "background:#1d4ed8;color:#ffffff;text-decoration:none;padding:10px 18px;"
    "border-radius:8px;display:inline-block"
)
_STYLE_FOOTER = "margin:24px 0 0;font-size:12px;color:#6b7280"


def _html(
    label: str,
    first_name: str,
    title: str,
    body: str,
    link: str,
    button: str = "Vezi rezervările tale",
) -> str:
    """Varianta HTML: un card simplu, cu tot textul escapat."""
    paragraphs = "".join(
        f'<p style="margin:0 0 12px">{escape(line)}</p>'
        for line in body.splitlines()
        if line.strip()
    )
    return f"""<!DOCTYPE html>
<html lang="ro">
<body style="{_STYLE_BODY}">
  <table role="presentation" width="100%" cellpadding="0" cellspacing="0">
    <tr><td align="center">
      <table role="presentation" width="560" cellpadding="0" cellspacing="0"
             style="{_STYLE_CARD}">
        <tr><td>
          <p style="{_STYLE_LABEL}">{escape(label)}</p>
          <h1 style="{_STYLE_TITLE}">{escape(title)}</h1>
          <p style="margin:0 0 12px">Bună, {escape(first_name)},</p>
          {paragraphs}
          <p style="margin:20px 0">
            <a href="{escape(link, quote=True)}"
               style="{_STYLE_BUTTON}">{escape(button)}</a>
          </p>
          <p style="{_STYLE_FOOTER}">{escape(_FOOTER)}</p>
        </td></tr>
      </table>
    </td></tr>
  </table>
</body>
</html>
"""


def build_monthly_report_email(
    admin: User,
    settings: Settings,
    month_label: str,
    summary_lines: list[str],
    pdf: bytes,
    filename: str,
) -> EmailMessage:
    """Raportul lunar (KAN-113): un rezumat în e-mail și raportul complet în PDF,
    atașat. `month_label` este de forma „noiembrie 2026”."""
    name = _one_line(f"{admin.first_name} {admin.last_name}")
    title = f"Raportul de activitate – {month_label}"
    body = (
        f"Raportul de activitate al bazei sportive pentru {month_label} este atașat "
        "(PDF).\n" + "\n".join(summary_lines)
    )
    link = settings.frontend_url.rstrip("/") + ADMIN_REPORTS_PATH

    message = EmailMessage()
    message["Subject"] = f"USV Sport · {_one_line(title)}"
    message["From"] = settings.email_from
    message["To"] = formataddr((name, admin.email.strip()))
    sender_domain = parseaddr(settings.email_from)[1].rpartition("@")[2]
    message["Message-ID"] = make_msgid(domain=sender_domain or None)
    message["Auto-Submitted"] = "auto-generated"
    message.set_content(
        f"Bună, {admin.first_name},\n\n{body}\n\n"
        f"Rapoartele din aplicație: {link}\n\n--\n{_FOOTER}\n"
    )
    message.add_alternative(
        _html("Raport lunar", admin.first_name, title, body, link, "Vezi rapoartele"),
        subtype="html",
    )
    message.add_attachment(
        pdf, maintype="application", subtype="pdf", filename=filename
    )
    return message
