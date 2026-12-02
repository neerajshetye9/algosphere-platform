#!/usr/bin/env python3
"""
Resumable, structure-preserving S3 Historical Parquet Sync & Verification CLI.

- Preserves exact partition layout (`spot/`, `futures/`, `options/underlying=.../year=.../month=.../part.parquet`, `_manifest.json`).
- Supports `--dry-run` and resumable uploads (skips remote objects whose exact byte size already matches local size).
- Verifies total object counts and total byte sizes after upload.
- Never deletes existing S3 objects automatically.
- Never modifies local Parquet files or manifests.
"""
from __future__ import annotations

import argparse
import os
import sys
from typing import Dict, List, Tuple

import boto3
from boto3.s3.transfer import TransferConfig


def collect_local_files(source_dir: str) -> List[Tuple[str, str, int]]:
    abs_root = os.path.abspath(os.path.expanduser(source_dir))
    if not os.path.isdir(abs_root):
        raise FileNotFoundError(f"Source directory not found: {abs_root}")

    collected: List[Tuple[str, str, int]] = []
    for cur_root, _, files in os.walk(abs_root):
        for fname in files:
            if fname.startswith("."):
                continue
            local_path = os.path.join(cur_root, fname)
            rel_key = os.path.relpath(local_path, abs_root).replace(os.sep, "/")
            size = os.path.getsize(local_path)
            collected.append((local_path, rel_key, size))
    collected.sort(key=lambda item: item[1])
    return collected


def list_existing_s3_objects(s3_client: any, bucket: str, prefix: str) -> Dict[str, int]:
    existing: Dict[str, int] = {}
    norm_prefix = prefix.strip("/")
    kwargs = {"Bucket": bucket}
    if norm_prefix:
        kwargs["Prefix"] = norm_prefix + "/"
    paginator = s3_client.get_paginator("list_objects_v2")
    for page in paginator.paginate(**kwargs):
        for obj in page.get("Contents", []):
            existing[obj["Key"]] = int(obj["Size"])
    return existing


def sync_dataset_to_s3(
    source_dir: str,
    bucket: str,
    prefix: str = "historical/nifty",
    *,
    region: str = "ap-south-1",
    dry_run: bool = False,
    verify: bool = True,
    s3_client: any = None,
) -> Dict[str, int]:
    client = s3_client or boto3.client("s3", region_name=region)
    norm_prefix = prefix.strip("/")
    local_files = collect_local_files(source_dir)
    remote_sizes = list_existing_s3_objects(client, bucket, norm_prefix)

    transfer_cfg = TransferConfig(
        multipart_threshold=32 * 1024 * 1024,
        multipart_chunksize=16 * 1024 * 1024,
        max_concurrency=4,
        use_threads=True,
    )

    uploaded = 0
    skipped = 0
    bytes_uploaded = 0
    total_local_bytes = sum(sz for _, _, sz in local_files)

    for local_path, rel_key, size in local_files:
        s3_key = f"{norm_prefix}/{rel_key}" if norm_prefix else rel_key
        if remote_sizes.get(s3_key) == size:
            skipped += 1
            continue
        if dry_run:
            print(f"[DRY-RUN] Would upload s3://{bucket}/{s3_key} ({size} bytes)")
            uploaded += 1
            bytes_uploaded += size
            continue
        client.upload_file(local_path, bucket, s3_key, Config=transfer_cfg)
        uploaded += 1
        bytes_uploaded += size

    verified_count = 0
    verified_bytes = 0
    mismatches = 0
    if verify and not dry_run:
        post_remote = list_existing_s3_objects(client, bucket, norm_prefix)
        for _, rel_key, size in local_files:
            s3_key = f"{norm_prefix}/{rel_key}" if norm_prefix else rel_key
            if post_remote.get(s3_key) == size:
                verified_count += 1
                verified_bytes += size
            else:
                mismatches += 1
                print(
                    f"MISMATCH: s3://{bucket}/{s3_key} expected={size} actual={post_remote.get(s3_key)}",
                    file=sys.stderr,
                )

    return {
        "total_files": len(local_files),
        "total_bytes": total_local_bytes,
        "uploaded": uploaded,
        "skipped_existing": skipped,
        "bytes_uploaded": bytes_uploaded,
        "verified_count": verified_count,
        "verified_bytes": verified_bytes,
        "mismatches": mismatches,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Upload partitioned historical dataset to S3 safely.")
    parser.add_argument("--source", required=True, help="Local dataset root directory (e.g. /path/to/Dataset)")
    parser.add_argument("--bucket", required=True, help="Target S3 bucket name")
    parser.add_argument("--prefix", default="historical/nifty", help="Target S3 key prefix (default: historical/nifty)")
    parser.add_argument("--region", default="ap-south-1", help="AWS region (default: ap-south-1)")
    parser.add_argument("--dry-run", action="store_true", help="Plan upload without transferring objects")
    parser.add_argument("--no-verify", action="store_true", help="Skip post-upload count/size verification")
    args = parser.parse_args()

    summary = sync_dataset_to_s3(
        source_dir=args.source,
        bucket=args.bucket,
        prefix=args.prefix,
        region=args.region,
        dry_run=args.dry_run,
        verify=not args.no_verify,
    )
    print(summary)
    return 1 if summary.get("mismatches", 0) > 0 else 0


if __name__ == "__main__":
    raise SystemExit(main())
