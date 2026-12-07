from unittest.mock import MagicMock

import pytest

from shrunk.models.link import creation_schema
from shrunk.settings import load_settings
from shrunk.util.mail import Mail


def test_testing_link_schema_exposes_security_bypass_only_in_test_mode():
    assert "bypass_security_measures" in creation_schema(True)["properties"]
    assert "bypass_security_measures" not in creation_schema(False)["properties"]


def test_mail_preserves_multipart_recipients_and_errors(monkeypatch):
    import smtplib

    settings = load_settings().model_copy(update={"testing": False, "mail_use_tls": True})
    smtp = MagicMock()
    smtp.__enter__.return_value = smtp
    factory = MagicMock(return_value=smtp)
    monkeypatch.setattr(smtplib, "SMTP", factory)
    mail = Mail(settings)
    assert mail.send_mail("Subject", "Plain", "sender@example.test", ["alice@example.test"], "<p>HTML</p>") == 1
    email = smtp.send_message.call_args.args[0]
    assert email["Subject"] == "Subject"
    assert email["To"] == "alice@example.test"
    assert email.get_body(preferencelist=("plain",)).get_content().strip() == "Plain"
    assert email.get_body(preferencelist=("html",)).get_content().strip() == "<p>HTML</p>"
    smtp.starttls.assert_called_once()
    smtp.send_message.side_effect = smtplib.SMTPException("failed")
    with pytest.raises(smtplib.SMTPException):
        mail.send_mail("Subject", "Plain", "sender@example.test", ["alice@example.test"])
    assert mail.send_mail("Subject", "Plain", "sender@example.test", ["alice@example.test"], fail_silently=True) == 0


def test_mail_suppression_uses_testing_default(monkeypatch):
    import smtplib

    factory = MagicMock()
    monkeypatch.setattr(smtplib, "SMTP", factory)
    settings = load_settings().model_copy(update={"testing": True, "mail_suppress_send": None})
    assert Mail(settings).send_mail("Subject", "Plain", "sender@example.test", ["alice@example.test"]) == 1
    factory.assert_not_called()
