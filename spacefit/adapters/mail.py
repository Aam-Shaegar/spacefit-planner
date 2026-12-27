import base64
import io
import smtplib
import ssl
from collections.abc import Iterator
from contextlib import contextmanager
from email.message import EmailMessage

import pyotp
from cryptography.fernet import Fernet, InvalidToken
from PIL import Image
from reportlab.graphics.barcode import qrencoder

from spacefit.domain.team import Enrollment
from spacefit.domain.views import SessionInfo
from spacefit.service.errors import Unavailable


class SmtpMail:
    def __init__(self, host: str, port: int, sender: str, username: str, password: str, tls: bool):
        self.host = host
        self.port = port
        self.sender = sender
        self.username = username
        self.password = password
        self.tls = tls

    @contextmanager
    def connection(self) -> Iterator[smtplib.SMTP]:
        if not self.host:
            raise Unavailable("Почтовый сервер не подключён")
        try:
            with smtplib.SMTP(self.host, self.port, timeout=8) as client:
                if self.tls:
                    client.starttls(context=ssl.create_default_context())
                if self.username:
                    client.login(self.username, self.password)
                yield client
        except (OSError, smtplib.SMTPException) as exc:
            raise Unavailable("Не удалось доставить письмо. Повторите позже.") from exc

    def send(self, email: str, subject: str, body: str) -> None:
        message = EmailMessage()
        message["Subject"] = subject
        message["From"] = self.sender
        message["To"] = email
        message.set_content(body)
        with self.connection() as client:
            client.send_message(message)


def enrollment_uri(info: SessionInfo, secret: str) -> str:
    account = info.email or info.actor
    issuer = (info.site.brand.title if info.site else info.name).replace(":", " ").strip()[
        :48
    ] or info.org
    totp = pyotp.TOTP(secret)
    compact = info.org[:36]
    uri = totp.provisioning_uri(name=account, issuer_name=issuer)
    if len(uri) > 175:
        uri = totp.provisioning_uri(name=account, issuer_name=compact)
    if len(uri) > 175:
        uri = totp.provisioning_uri(name=info.actor[:32], issuer_name=compact)
    return uri


def qr_image(uri: str) -> str:
    qr = qrencoder.QRCode(None, qrencoder.QRErrorCorrectLevel.M)
    qr.addData(uri)
    qr.make()
    n = qr.getModuleCount()
    image = Image.new("L", (n + 8, n + 8), 255)
    for y in range(n):
        for x in range(n):
            if qr.isDark(y, x):
                image.putpixel((x + 4, y + 4), 0)
    width = (n + 8) * 6
    stream = io.BytesIO()
    image.resize((width, width), Image.Resampling.NEAREST).save(stream, format="PNG")
    return base64.b64encode(stream.getvalue()).decode("ascii")


class TotpVerifier:
    def __init__(self, keys: dict[str, str], enrollment: str = ""):
        self.keys = keys
        self.vault = Fernet(enrollment) if enrollment else None
        self.enabled = self.vault is not None

    def setup(self, info: SessionInfo, key: str) -> tuple[Enrollment, bytes]:
        if not self.vault or not info.email:
            raise Unavailable("Не подключена регистрация")
        secret = pyotp.random_base32()
        uri = enrollment_uri(info, secret)
        output = Enrollment(id=key, seed=secret, qr=qr_image(uri))
        return output, self.vault.encrypt(f"{info.org}/{info.actor}/{secret}".encode())

    def verify(
        self, org: str, actor: str, code: str, now: int, sealed: bytes | None = None
    ) -> bool:
        secret = self.keys.get(f"{org}/{actor}")
        if sealed is not None:
            if not self.vault:
                return False
            try:
                bound_org, bound_actor, secret = self.vault.decrypt(sealed).decode().split("/")
            except (InvalidToken, ValueError):
                return False
            if (bound_org, bound_actor) != (org, actor):
                return False
        if not secret:
            return False
        return bool(pyotp.TOTP(secret).verify(code, for_time=now))
