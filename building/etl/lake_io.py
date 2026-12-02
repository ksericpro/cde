"""Shared Lakehouse I/O helper supporting both local `.lake/` directory and live MinIO S3."""

from __future__ import annotations

import logging
from io import BytesIO
from pathlib import Path
from typing import Any

import polars as pl

logger = logging.getLogger("cde.building.lake_io")


class LakeIO:
    """Unified Bronze/Silver/Gold object storage client (MinIO S3 or local filesystem)."""

    def __init__(
        self,
        *,
        minio_enabled: bool = False,
        endpoint: str = "http://localhost:9000",
        access_key: str = "cdeadmin",
        secret_key: str = "cdepassword123",
        local_lake_dir: str | Path = "./.lake",
    ) -> None:
        self.minio_enabled = minio_enabled
        self.local_lake_dir = Path(local_lake_dir)
        self._s3 = None
        if minio_enabled:
            import boto3

            self._s3 = boto3.client(
                "s3",
                endpoint_url=endpoint,
                aws_access_key_id=access_key,
                aws_secret_access_key=secret_key,
            )

    def ensure_buckets(self, buckets: list[str]) -> None:
        if self._s3 is None:
            for b in buckets:
                (self.local_lake_dir / b).mkdir(parents=True, exist_ok=True)
            return

        from botocore.exceptions import ClientError

        for bucket in buckets:
            try:
                self._s3.head_bucket(Bucket=bucket)
            except ClientError:
                try:
                    self._s3.create_bucket(Bucket=bucket)
                    logger.info("Created MinIO bucket '%s'", bucket)
                except ClientError as exc:
                    logger.warning("Could not create bucket '%s': %s", bucket, exc)

    def put_bytes(self, bucket: str, key: str, data: bytes, content_type: str = "application/octet-stream") -> str:
        clean_key = key.lstrip("/")
        if self._s3 is not None:
            self.ensure_buckets([bucket])
            self._s3.put_object(Bucket=bucket, Key=clean_key, Body=data, ContentType=content_type)
            return f"s3://{bucket}/{clean_key}"

        out_path = self.local_lake_dir / bucket / clean_key
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(data)
        return str(out_path)

    def get_bytes(self, bucket: str, key: str) -> bytes:
        clean_key = key.lstrip("/")
        if self._s3 is not None:
            resp = self._s3.get_object(Bucket=bucket, Key=clean_key)
            return resp["Body"].read()

        return (self.local_lake_dir / bucket / clean_key).read_bytes()

    def list_keys(self, bucket: str, prefix: str = "") -> list[str]:
        clean_prefix = prefix.lstrip("/")
        if self._s3 is not None:
            keys: list[str] = []
            paginator = self._s3.get_paginator("list_objects_v2")
            for page in paginator.paginate(Bucket=bucket, Prefix=clean_prefix):
                for obj in page.get("Contents", []):
                    keys.append(obj["Key"])
            return sorted(keys)

        base = self.local_lake_dir / bucket
        search_root = base / clean_prefix if clean_prefix else base
        if not search_root.exists():
            return []
        return sorted(
            str(p.relative_to(base)).replace("\\", "/")
            for p in search_root.rglob("*")
            if p.is_file()
        )

    def write_parquet(self, df: pl.DataFrame, bucket: str, key: str) -> str:
        buf = BytesIO()
        df.write_parquet(buf)
        return self.put_bytes(bucket, key, buf.getvalue(), content_type="application/vnd.apache.parquet")

    def read_parquet(self, bucket: str, key: str) -> pl.DataFrame:
        return pl.read_parquet(BytesIO(self.get_bytes(bucket, key)))

    def read_parquet_prefix(self, bucket: str, prefix: str) -> list[dict[str, Any]]:
        keys = [k for k in self.list_keys(bucket, prefix) if k.endswith(".parquet")]
        if not keys:
            return []
        frames = [self.read_parquet(bucket, k) for k in keys]
        combined = pl.concat(frames, how="diagonal_relaxed")
        return combined.to_dicts()
