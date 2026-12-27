from pathlib import PurePosixPath

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

from spacefit.domain.search import Scope
from spacefit.service.errors import Missing


class S3Store:
    def __init__(
        self, endpoint: str, bucket: str, access: str, secret: str, region: str = "us-east-1"
    ):
        self.bucket = bucket
        self.client = boto3.client(
            "s3",
            endpoint_url=endpoint,
            region_name=region,
            aws_access_key_id=access,
            aws_secret_access_key=secret,
            config=Config(
                connect_timeout=3,
                read_timeout=12,
                signature_version="s3v4",
                retries={"mode": "standard", "total_max_attempts": 3},
                s3={"addressing_style": "path"},
                request_checksum_calculation="when_required",
            ),
        )

    @staticmethod
    def path(scope: Scope, key: str) -> str:
        value = PurePosixPath(key)
        if (
            not key
            or value.is_absolute()
            or ".." in value.parts
            or str(value) != key
            or "\\" in key
        ):
            raise ValueError("Недопустимый ключ")
        return f"{scope.org}/{scope.project}/{key}"

    def put(self, scope: Scope, key: str, data: bytes, content_type: str) -> None:
        self.client.put_object(
            Bucket=self.bucket, Key=self.path(scope, key), Body=data, ContentType=content_type
        )

    def read(self, scope: Scope, key: str) -> bytes:
        try:
            result = self.client.get_object(Bucket=self.bucket, Key=self.path(scope, key))
        except ClientError as error:
            if error.response["ResponseMetadata"]["HTTPStatusCode"] == 404:
                raise Missing("Файл удалён") from error
            raise
        with result["Body"] as body:
            return body.read()

    def read_url(self, scope: Scope, key: str, ttl: int) -> str:
        if not 1 <= ttl <= 300:
            raise ValueError("Срок ссылки вне предела")
        return self.client.generate_presigned_url(
            "get_object",
            Params={"Bucket": self.bucket, "Key": self.path(scope, key)},
            ExpiresIn=ttl,
        )

    def delete(self, scope: Scope, key: str) -> None:
        self.client.delete_object(Bucket=self.bucket, Key=self.path(scope, key))

    def purge(self, scope: Scope) -> None:
        prefix = f"{scope.org}/{scope.project}/"
        for page in self.client.get_paginator("list_objects_v2").paginate(
            Bucket=self.bucket, Prefix=prefix
        ):
            for entry in page.get("Contents", ()):
                self.delete(scope, entry["Key"].removeprefix(prefix))

    def empty(self) -> None:
        if self.client.list_objects_v2(Bucket=self.bucket, MaxKeys=1).get("Contents"):
            raise ValueError("Для восстановления нужен пустой бакет")

    def ready(self) -> None:
        self.client.head_bucket(Bucket=self.bucket)
