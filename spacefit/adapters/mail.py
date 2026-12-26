import smtplib
import ssl
from email.message import EmailMessage

import pyotp

from spacefit.service.errors import Unavailable


class SmtpMail:
    def __init__(self, host: str, port: int, sender: str, username: str, password: str, tls: bool):
        self.host = host
        self.port = port
        self.sender = sender
        self.username = username
        self.password = password
        self.tls = tls

    def send(self, email: str, subject: str, body: str) -> None:
        if not self.host:
            raise Unavailable("Почтовый сервер не подключён")
        message = EmailMessage()
        message["Subject"] = subject
        message["From"] = self.sender
        message["To"] = email
        message.set_content(body)
        try:
            with smtplib.SMTP(self.host, self.port, timeout=8) as client:
                if self.tls:
                    client.starttls(context=ssl.create_default_context())
                if self.username:
                    client.login(self.username, self.password)
                client.send_message(message)
        except (OSError, smtplib.SMTPException) as exc:
            raise Unavailable("Не удалось доставить письмо. Повторите позже.") from exc


class TotpVerifier:
    def __init__(self, keys: dict[str, str]):
        self.keys = keys

    def verify(self, org: str, actor: str, code: str, now: int) -> bool:
        secret = self.keys.get(f"{org}/{actor}")
        if not secret:
            return False
        return bool(pyotp.TOTP(secret).verify(code, for_time=now))
