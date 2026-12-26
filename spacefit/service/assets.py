from hashlib import sha256
from typing import Protocol
from uuid import uuid4

from spacefit.domain.assets import Asset, FileInfo
from spacefit.domain.search import Scope
from spacefit.domain.vision import Crop, ExtractRequest
from spacefit.service.errors import BadInput, Missing
from spacefit.service.ports import BlobStore

MAX_FILE = 20 * 1024 * 1024


class Inspector(Protocol):
    def inspect(self, data: bytes) -> FileInfo: ...
    def cropped(self, data: bytes, page: int, crop: Crop) -> bytes: ...
    def preview(self, data: bytes, page: int, thumb: bool) -> bytes: ...


class AssetRepository(Protocol):
    def allow_upload(self, scope: Scope) -> None: ...
    def register(self, scope: Scope, asset: Asset) -> None: ...
    def lookup(self, scope: Scope, asset_id: str) -> Asset: ...


class AssetService:
    def __init__(self, repository: AssetRepository, store: BlobStore, inspector: Inspector):
        self.repository = repository
        self.store = store
        self.inspector = inspector

    def ingest(self, scope: Scope, data: bytes) -> Asset:
        self.repository.allow_upload(scope)
        if not 0 < len(data) <= MAX_FILE:
            raise BadInput("file", "Выберите файл до 20 МБ")
        asset_id = uuid4().hex
        tmp = f"staging/{asset_id}"
        original = f"assets/{asset_id}"
        self.store.put(scope, tmp, data, "application/octet-stream")
        try:
            info = self.inspector.inspect(data)
            asset = Asset(
                id=asset_id, size=len(data), sha256=sha256(data).hexdigest(), **info.model_dump()
            )
            self.store.put(scope, original, data, info.mime)
            try:
                self.repository.register(scope, asset)
            except Exception:
                self.store.delete(scope, original)
                raise
            return asset
        finally:
            self.store.delete(scope, tmp)

    def annotation(self, scope: Scope, request: ExtractRequest) -> bytes:
        data = self.store.read(scope, "assets/" + request.asset_id)
        return self.inspector.cropped(data, request.page, request.crop)

    def preview(self, scope: Scope, asset_id: str, page: int, thumb: bool) -> bytes:
        asset = self.repository.lookup(scope, asset_id)
        if not 0 <= page < len(asset.pages):
            raise BadInput("page", "Нет такой страницы")
        key = f"previews/{asset_id}/{page}-{'thumb' if thumb else 'full'}"
        try:
            return self.store.read(scope, key)
        except Missing:
            data = self.store.read(scope, f"assets/{asset_id}")
            image = self.inspector.preview(data, page, thumb)
            self.store.put(scope, key, image, "image/png")
            try:
                self.repository.lookup(scope, asset_id)
            except Missing:
                self.store.delete(scope, key)
                raise
            return image
