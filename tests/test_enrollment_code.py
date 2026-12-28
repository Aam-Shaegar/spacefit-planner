import base64

import cv2
import numpy as np
import pyotp
import pytest
from cryptography.fernet import Fernet

from spacefit.adapters.mail import TotpVerifier
from spacefit.domain.views import SessionInfo


def decode(data: str) -> str:
    qr = cv2.imdecode(np.frombuffer(base64.b64decode(data), np.uint8), 0)
    assert qr is not None
    assert qr.shape[0] == qr.shape[1] and qr.shape[0] % 6 == 0
    assert np.all(qr[:24] == 255) and np.all(qr[-24:] == 255)
    assert np.all(qr[:, :24] == 255) and np.all(qr[:, -24:] == 255)
    end = qr.shape[0] - 25
    corners = np.array([[[24, 24], [end, 24], [end, end], [24, end]]], np.float32)
    camera = cv2.QRCodeDetector()
    return camera.detectAndDecode(qr)[0] or camera.decode(qr, corners)[0]


@pytest.mark.parametrize(
    "title", ["Studio", "Северный квартал", "Дом с видом на озеро и набережную " * 3]
)
@pytest.mark.parametrize(
    "mail", ["staff@example.org", "сотрудник-на-объекте-" * 2 + "@example.org"]
)
def test_enrollment_raster_remains_compact_and_bound_to_person(title, mail):
    info = SessionInfo(
        org="north",
        actor="staff-member",
        name=title,
        catalog_revision="initial",
        projects=(),
        email=mail,
    )
    setup, _ = TotpVerifier({}, Fernet.generate_key().decode()).setup(info, "claim")
    assert len(base64.b64decode(setup.qr)) < 10000
    uri = decode(setup.qr)
    size = len(uri)
    assert 0 < size <= 175
    otp = pyotp.parse_uri(uri)
    assert otp.secret == setup.seed and isinstance(otp, pyotp.TOTP)
    assert otp.issuer in (title.strip(), "north")
    assert otp.name in (info.email, info.actor)
    assert otp.at(12345) == pyotp.TOTP(setup.seed).at(12345)
