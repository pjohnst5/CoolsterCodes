#!/usr/bin/env python3
"""Copy and byte-verify published Azure blobs into S3 without deleting objects."""

import argparse
import base64
from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
CACHE_CONTROL = "public, max-age=86400"


def command(*args):
    result = subprocess.run(args, check=True, capture_output=True, text=True)
    return json.loads(result.stdout) if result.stdout.strip() else {}


def aws(*args):
    return command("aws", "--no-cli-pager", "--output", "json", *args)


def azure_inventory(args):
    return command(
        "az", "storage", "blob", "list", "--account-name", args.account,
        "--container-name", args.container, "--auth-mode", "login",
        "--only-show-errors", "--output", "json",
    )


def file_hash(path):
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def staging_path(directory, key):
    relative = PurePosixPath(key)
    if relative.is_absolute() or ".." in relative.parts or "\\" in key:
        raise ValueError(f"Unsafe blob key: {key!r}")
    path = directory.joinpath(*relative.parts)
    if not path.resolve().is_relative_to(directory.resolve()):
        raise ValueError(f"Blob key escapes staging directory: {key!r}")
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def verify_s3(bucket, key, local, directory):
    check_path = directory / f"verify-{hashlib.sha256(key.encode()).hexdigest()}"
    response = aws("s3api", "get-object", "--bucket", bucket, "--key", key, str(check_path))
    if check_path.stat().st_size != local.stat().st_size or file_hash(check_path) != file_hash(local):
        raise ValueError(f"Byte verification failed for s3://{bucket}/{key}")
    check_path.unlink()
    return response


def transfer_blob(args, blob, staging, destination):
    key = blob["name"]
    properties = blob["properties"]
    source = staging_path(staging / "source", key)
    # Always use the current Azure ETag, even on a resumed run.
    command(
        "az", "storage", "blob", "download", "--account-name", args.account,
        "--container-name", args.container, "--name", key,
        "--file", str(source), "--overwrite", "true",
        "--if-match", properties["etag"], "--auth-mode", "login",
        "--only-show-errors", "--output", "json",
    )
    if source.stat().st_size != properties["contentLength"]:
        raise ValueError(f"Azure size mismatch for {key}")
    settings = properties["contentSettings"]
    if settings.get("contentMd5"):
        md5 = hashlib.md5(source.read_bytes(), usedforsecurity=False).digest()
        if base64.b64encode(md5).decode() != settings["contentMd5"]:
            raise ValueError(f"Azure checksum mismatch for {key}")
    digest = file_hash(source)
    content_type = settings.get("contentType") or "application/octet-stream"
    same = False
    if key in destination:
        head = aws("s3api", "head-object", "--bucket", args.bucket, "--key", key)
        same = (
            head.get("Metadata", {}).get("sha256") == digest
            and head.get("ContentType") == content_type
            and head.get("CacheControl") == CACHE_CONTROL
        )
    if not same:
        aws(
            "s3api", "put-object", "--bucket", args.bucket, "--key", key,
            "--body", str(source), "--content-type", content_type,
            "--cache-control", CACHE_CONTROL,
            "--metadata", json.dumps({"sha256": digest}),
        )
    response = verify_s3(args.bucket, key, source, staging)
    if response.get("ContentType") != content_type:
        raise ValueError(f"Content type verification failed for {key}")
    return {
        "key": key, "bytes": source.stat().st_size, "sha256": digest,
        "content_type": content_type, "verified": True,
    }


def migrate(args):
    staging = args.staging_dir.expanduser().resolve()
    if staging == ROOT or staging.is_relative_to(ROOT):
        raise ValueError("--staging-dir must be outside the repository")
    staging.mkdir(parents=True, exist_ok=True)
    staging.chmod(0o700)
    aws("sts", "get-caller-identity")
    report_path = staging / "report.json"
    report = {"bucket": args.bucket, "complete": False, "objects": []}
    report_path.write_text(json.dumps(report, indent=2))
    inventory = azure_inventory(args)
    if not inventory:
        raise ValueError("Azure inventory is empty; refusing an unverified migration")
    (staging / "azure-inventory.json").write_text(json.dumps(inventory, indent=2))
    destination = {
        item["Key"]: item
        for item in aws("s3api", "list-objects-v2", "--bucket", args.bucket).get("Contents", [])
    }
    with ThreadPoolExecutor(max_workers=args.workers) as executor:
        futures = [executor.submit(transfer_blob, args, blob, staging, destination) for blob in inventory]
        try:
            for index, future in enumerate(as_completed(futures), 1):
                result = future.result()
                report["objects"].append(result)
                report_path.write_text(json.dumps(report, indent=2))
                print(f"Verified {index}/{len(inventory)}: {result['key']}", flush=True)
        except (subprocess.CalledProcessError, ValueError, OSError):
            for future in futures:
                future.cancel()
            raise

    before = {x["name"]: (x["properties"]["etag"], x["properties"]["contentLength"]) for x in inventory}
    after = {x["name"]: (x["properties"]["etag"], x["properties"]["contentLength"]) for x in azure_inventory(args)}
    if before != after:
        raise ValueError("Azure changed during the transfer; rerun before accepting migration")
    report["complete"] = True
    report_path.write_text(json.dumps(report, indent=2))
    print(f"Verified all {len(inventory)} blobs. Report: {report_path}")
    print("Source media and staging files were retained. Reconcile local files before enabling sync-media.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bucket", required=True)
    parser.add_argument("--staging-dir", required=True, type=Path)
    parser.add_argument("--account", default="coolstercodes")
    parser.add_argument("--container", default="public")
    parser.add_argument("--profile", default=os.environ.get("AWS_PROFILE"))
    parser.add_argument("--region", default=os.environ.get("AWS_REGION", "us-east-2"))
    parser.add_argument("--workers", type=int, choices=range(1, 17), default=8, metavar="1-16")
    args = parser.parse_args()
    os.environ["AWS_REGION"] = args.region
    os.environ["AWS_DEFAULT_REGION"] = args.region
    if args.profile:
        os.environ["AWS_PROFILE"] = args.profile
    migrate(args)


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as error:
        print(error.stderr or str(error), file=sys.stderr)
        sys.exit(error.returncode)
    except (ValueError, OSError) as error:
        print(f"Error: {error}", file=sys.stderr)
        sys.exit(1)
