"""Small synchronous mail helper."""

from email.message import EmailMessage
from email.utils import formatdate, make_msgid
import smtplib
import ssl
from typing import Any

from shrunk.settings import Settings


class Mail:
    def __init__(self, settings: Settings):
        self.settings = settings
        if settings.mail_use_ssl and settings.mail_use_tls:
            raise ValueError("MAIL_USE_SSL and MAIL_USE_TLS are mutually exclusive")

    def send_mail(
        self,
        subject: str,
        message: str,
        from_email: str,
        recipient_list: list[str],
        html_message: str | None = None,
        fail_silently: bool = False,
    ) -> int:
        if not recipient_list:
            return 0
        if self.settings.mail_suppress_send if self.settings.mail_suppress_send is not None else self.settings.testing:
            return 1
        email = EmailMessage()
        email["Subject"] = subject
        email["From"] = from_email
        email["To"] = ", ".join(recipient_list)
        email["Date"] = formatdate(localtime=True)
        email["Message-ID"] = make_msgid()
        email.set_content(message)
        if html_message:
            email.add_alternative(html_message, subtype="html")
        transport = smtplib.SMTP_SSL if self.settings.mail_use_ssl else smtplib.SMTP
        try:
            options: dict[str, Any] = {"timeout": self.settings.mail_timeout}
            with transport(self.settings.mail_server, self.settings.mail_port, **options) as connection:
                if self.settings.mail_use_tls:
                    connection.starttls(context=ssl.create_default_context())
                if self.settings.mail_username and self.settings.mail_password.get_secret_value():
                    connection.login(self.settings.mail_username, self.settings.mail_password.get_secret_value())
                connection.send_message(email, from_addr=from_email, to_addrs=recipient_list)
        except OSError, smtplib.SMTPException:
            if not fail_silently:
                raise
            return 0
        return 1
