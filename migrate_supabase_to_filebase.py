import argparse
import base64
import hashlib
import io
import json
import mimetypes
import re
import shutil
import sys
from pathlib import Path, PurePosixPath
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen
from zipfile import BadZipFile, ZipFile

import boto3
from botocore.exceptions import BotoCoreError, ClientError
from PIL import Image


ROOT = Path(__file__).resolve().parent
CONFIG_FILE = ROOT / ".env.migrate.local"
DOWNLOAD_DIR = ROOT / "supabase-downloads"
PAGE_SIZE = 1000


def load_config(require_supabase):
    if not CONFIG_FILE.is_file():
        raise FileNotFoundError(
            f"Missing {CONFIG_FILE.name}. Fill in the local migration config file."
        )

    config = {}
    for line in CONFIG_FILE.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        key, separator, value = line.partition("=")
        if not separator:
            raise ValueError(f"Invalid config line for {key or 'unknown key'}.")
        config[key.strip()] = value.strip().strip("\"'")

    required = [
        "FILEBASE_ACCESS_KEY",
        "FILEBASE_SECRET_KEY",
        "FILEBASE_BUCKET",
    ]
    if require_supabase:
        required.extend(
            ["SUPABASE_URL", "SUPABASE_SERVICE_ROLE_KEY", "SUPABASE_STORAGE_BUCKETS"]
        )
    missing = [
        key
        for key in required
        if not config.get(key)
        or "PASTE_" in config[key]
        or "YOUR_" in config[key]
    ]
    if missing:
        raise ValueError("Fill in these values in .env.migrate.local: " + ", ".join(missing))

    if require_supabase:
        config["SUPABASE_URL"] = config["SUPABASE_URL"].rstrip("/")
        config["SUPABASE_STORAGE_BUCKETS"] = [
            bucket.strip()
            for bucket in config["SUPABASE_STORAGE_BUCKETS"].split(",")
            if bucket.strip()
        ]
        if not config["SUPABASE_STORAGE_BUCKETS"]:
            raise ValueError("SUPABASE_STORAGE_BUCKETS must name at least one bucket.")
    config.setdefault("FILEBASE_ENDPOINT_URL", "https://s3.filebase.com")
    config.setdefault("FILEBASE_REGION", "us-east-1")
    return config


def supabase_request(config, path, method="GET", body=None):
    headers = {
        "apikey": config["SUPABASE_SERVICE_ROLE_KEY"],
        "Authorization": "Bearer " + config["SUPABASE_SERVICE_ROLE_KEY"],
    }
    data = None
    if body is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(body).encode("utf-8")

    request = Request(
        config["SUPABASE_URL"] + path,
        data=data,
        headers=headers,
        method=method,
    )
    try:
        return urlopen(request, timeout=120)
    except HTTPError as error:
        detail = error.read().decode("utf-8", errors="replace")
        raise RuntimeError(
            f"Supabase request failed ({error.code}): {detail}"
        ) from error
    except URLError as error:
        raise RuntimeError(f"Could not connect to Supabase: {error.reason}") from error


def list_objects(config, bucket, prefix):
    objects = []
    offset = 0
    while True:
        response = supabase_request(
            config,
            "/storage/v1/object/list/" + quote(bucket, safe=""),
            method="POST",
            body={
                "prefix": prefix,
                "limit": PAGE_SIZE,
                "offset": offset,
                "sortBy": {"column": "name", "order": "asc"},
            },
        )
        with response:
            page = json.load(response)
        if not isinstance(page, list):
            raise RuntimeError(f"Unexpected listing response for bucket {bucket}.")
        objects.extend(page)
        if len(page) < PAGE_SIZE:
            break
        offset += len(page)
    return objects


def safe_local_path(bucket, object_key):
    relative = PurePosixPath(bucket, object_key)
    if relative.is_absolute() or ".." in relative.parts:
        raise ValueError(f"Unsafe storage object path: {bucket}/{object_key}")
    target = DOWNLOAD_DIR.joinpath(*relative.parts).resolve()
    target.relative_to(DOWNLOAD_DIR.resolve())
    return target


def download_object(config, bucket, object_key, target):
    encoded_key = quote(object_key, safe="/")
    path = (
        "/storage/v1/object/authenticated/"
        + quote(bucket, safe="")
        + "/"
        + encoded_key
    )
    response = supabase_request(config, path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with response, target.open("wb") as output:
        while True:
            chunk = response.read(1024 * 1024)
            if not chunk:
                break
            output.write(chunk)


def migrate_bucket(config, s3, source_bucket):
    pending_prefixes = [""]
    downloaded = 0

    while pending_prefixes:
        prefix = pending_prefixes.pop()
        for item in list_objects(config, source_bucket, prefix):
            name = item.get("name")
            if not isinstance(name, str) or not name or name in (".", ".."):
                continue

            object_key = prefix + name
            if not item.get("id"):
                pending_prefixes.append(object_key.rstrip("/") + "/")
                continue

            local_path = safe_local_path(source_bucket, object_key)
            download_object(config, source_bucket, object_key, local_path)
            content_type = (
                (item.get("metadata") or {}).get("mimetype")
                or mimetypes.guess_type(object_key)[0]
                or "application/octet-stream"
            )
            target_key = source_bucket + "/" + object_key
            s3.upload_file(
                str(local_path),
                config["FILEBASE_BUCKET"],
                target_key,
                ExtraArgs={"ContentType": content_type},
            )
            downloaded += 1
            print(f"[{source_bucket}] Copied {object_key}")

    return downloaded


def migrate_archive(config, s3, archive_path):
    archive_path = archive_path.resolve()
    copied = 0
    with ZipFile(archive_path) as archive:
        for entry in archive.infolist():
            if entry.is_dir():
                continue
            parts = PurePosixPath(entry.filename).parts
            if len(parts) < 3 or parts[1] not in ("images", "audio"):
                raise ValueError(
                    f"Unexpected storage export path in archive: {entry.filename}"
                )
            if entry.external_attr >> 28 == 0xA:
                raise ValueError(f"Refusing symbolic link in archive: {entry.filename}")

            source_bucket = parts[1]
            object_key = "/".join(parts[2:])
            if not object_key:
                continue
            local_path = safe_local_path(source_bucket, object_key)
            local_path.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(entry) as source, local_path.open("wb") as target:
                shutil.copyfileobj(source, target, length=1024 * 1024)

            content_type = mimetypes.guess_type(object_key)[0] or "application/octet-stream"
            target_key = source_bucket + "/" + object_key
            s3.upload_file(
                str(local_path),
                config["FILEBASE_BUCKET"],
                target_key,
                ExtraArgs={"ContentType": content_type},
            )
            copied += 1
            print(f"[{source_bucket}] Copied {object_key}")
    return copied


def migrate_embedded_design_images(config, s3):
    offset = 0
    copied = 0
    while True:
        response = supabase_request(
            config,
            "/rest/v1/design?select=id,image&limit=500&offset=" + str(offset),
        )
        with response:
            rows = json.load(response)
        if not isinstance(rows, list):
            raise RuntimeError("Unexpected response while listing design rows.")

        for row in rows:
            data_url = row.get("image")
            if not isinstance(data_url, str) or not data_url.startswith("data:image/"):
                continue
            match = re.fullmatch(
                r"data:(image/(?:png|jpe?g|webp|gif));base64,([A-Za-z0-9+/=\r\n]+)",
                data_url,
            )
            if not match:
                raise ValueError(f"Unsupported embedded image format in design row {row.get('id')}.")

            content_type, encoded = match.groups()
            image_bytes = base64.b64decode("".join(encoded.split()), validate=True)
            extension = {
                "image/jpeg": "jpg",
                "image/jpg": "jpg",
                "image/png": "png",
                "image/webp": "webp",
                "image/gif": "gif",
            }[content_type]
            row_id = str(row.get("id", ""))
            if not row_id:
                raise ValueError("A design row with an embedded image has no ID.")
            image_hash = hashlib.sha256(row_id.encode("utf-8")).hexdigest()[:20]
            object_key = f"images/database-design/{image_hash}.{extension}"
            local_path = safe_local_path("database-design", object_key)
            local_path.parent.mkdir(parents=True, exist_ok=True)
            local_path.write_bytes(image_bytes)
            s3.upload_file(
                str(local_path),
                config["FILEBASE_BUCKET"],
                object_key,
                ExtraArgs={"ContentType": content_type},
            )
            copied += 1

        if len(rows) < 500:
            break
        offset += len(rows)

    return copied


def convert_design_images_to_jpeg(config, s3):
    rows = []
    offset = 0
    while True:
        response = supabase_request(
            config,
            "/rest/v1/design?select=id,image&limit=500&offset=" + str(offset),
        )
        with response:
            page = json.load(response)
        if not isinstance(page, list):
            raise RuntimeError("Unexpected response while listing design rows.")
        rows.extend(page)
        if len(page) < 500:
            break
        offset += len(page)

    converted = []
    for row in rows:
        data_url = row.get("image")
        if not isinstance(data_url, str) or not data_url.startswith("data:image/"):
            continue
        if data_url.startswith("data:image/jpeg;base64,"):
            continue
        match = re.fullmatch(
            r"data:image/(?:png|jpe?g|webp|gif);base64,([A-Za-z0-9+/=\r\n]+)",
            data_url,
        )
        if not match:
            raise ValueError(f"Unsupported embedded image format in design row {row.get('id')}.")

        row_id = str(row.get("id", ""))
        if not row_id:
            raise ValueError("A design row with an embedded image has no ID.")
        original_bytes = base64.b64decode("".join(match.group(1).split()), validate=True)
        with Image.open(io.BytesIO(original_bytes)) as source:
            source.load()
            rgba = source.convert("RGBA")
            jpeg = Image.new("RGB", rgba.size, (255, 255, 255))
            jpeg.paste(rgba, mask=rgba.getchannel("A"))
            output = io.BytesIO()
            jpeg.save(output, format="JPEG", quality=90, optimize=True)
            jpeg_bytes = output.getvalue()

        image_hash = hashlib.sha256(row_id.encode("utf-8")).hexdigest()[:20]
        object_key = f"images/database-design/{image_hash}.jpg"
        local_path = safe_local_path("database-design", object_key)
        local_path.parent.mkdir(parents=True, exist_ok=True)
        local_path.write_bytes(jpeg_bytes)
        s3.upload_file(
            str(local_path),
            config["FILEBASE_BUCKET"],
            object_key,
            ExtraArgs={"ContentType": "image/jpeg"},
        )
        stored = s3.head_object(Bucket=config["FILEBASE_BUCKET"], Key=object_key)
        if stored.get("ContentLength") != len(jpeg_bytes):
            raise RuntimeError(f"Filebase verification failed for {object_key}.")

        converted.append(
            {
                "id": row_id,
                "old_image": data_url,
                "new_image": "data:image/jpeg;base64,"
                + base64.b64encode(jpeg_bytes).decode("ascii"),
            }
        )

    updated = []
    try:
        for item in converted:
            response = supabase_request(
                config,
                "/rest/v1/design?id=eq." + quote(item["id"], safe=""),
                method="PATCH",
                body={"image": item["new_image"]},
            )
            with response:
                response.read()
            updated.append(item)
    except (RuntimeError, HTTPError) as update_error:
        rollback_errors = []
        for item in reversed(updated):
            try:
                response = supabase_request(
                    config,
                    "/rest/v1/design?id=eq." + quote(item["id"], safe=""),
                    method="PATCH",
                    body={"image": item["old_image"]},
                )
                with response:
                    response.read()
            except (RuntimeError, HTTPError) as rollback_error:
                rollback_errors.append(rollback_error)
        if rollback_errors:
            raise RuntimeError(
                f"Database update failed; rollback also failed for "
                f"{len(rollback_errors)} row(s). Verify design.image values."
            ) from update_error
        raise RuntimeError(
            "Database update failed; all previously changed rows were restored."
        ) from update_error

    return len(converted)


def main():
    parser = argparse.ArgumentParser(
        description="Copy Supabase Storage files to Filebase."
    )
    parser.add_argument(
        "--archive",
        type=Path,
        help="Migrate a local Supabase storage export ZIP instead of connecting to Supabase.",
    )
    parser.add_argument(
        "--embedded-design-images",
        action="store_true",
        help="Upload base64 images from design rows as private Filebase objects without changing database rows.",
    )
    parser.add_argument(
        "--convert-design-images-to-jpeg",
        action="store_true",
        help="Upload JPEG copies and replace design.image values with JPEG data URLs for the website.",
    )
    args = parser.parse_args()

    if sum(
        bool(option)
        for option in (
            args.archive,
            args.embedded_design_images,
            args.convert_design_images_to_jpeg,
        )
    ) > 1:
        parser.error("Choose only one migration mode.")
    config = load_config(
        require_supabase=(
            args.archive is None
            or args.embedded_design_images
            or args.convert_design_images_to_jpeg
        )
    )
    s3 = boto3.client(
        "s3",
        endpoint_url=config["FILEBASE_ENDPOINT_URL"],
        region_name=config["FILEBASE_REGION"],
        aws_access_key_id=config["FILEBASE_ACCESS_KEY"],
        aws_secret_access_key=config["FILEBASE_SECRET_KEY"],
    )

    if args.archive:
        try:
            with ZipFile(args.archive):
                pass
        except (BadZipFile, OSError) as error:
            raise ValueError(f"Could not read storage export ZIP: {error}") from error
        s3.head_bucket(Bucket=config["FILEBASE_BUCKET"])
        print(f"Starting local archive: {args.archive.name}")
        total = migrate_archive(config, s3, args.archive)
    elif args.embedded_design_images:
        s3.head_bucket(Bucket=config["FILEBASE_BUCKET"])
        print("Starting embedded design image upload (database rows will not be changed).")
        total = migrate_embedded_design_images(config, s3)
    elif args.convert_design_images_to_jpeg:
        s3.head_bucket(Bucket=config["FILEBASE_BUCKET"])
        print("Converting embedded design images to JPEG and updating database rows.")
        total = convert_design_images_to_jpeg(config, s3)
    else:
        total = 0
        for bucket in config["SUPABASE_STORAGE_BUCKETS"]:
            print(f"Starting bucket: {bucket}")
            total += migrate_bucket(config, s3, bucket)

    print(f"Done. Copied {total} file(s) to Filebase.")
    print(f"Local copies are in: {DOWNLOAD_DIR}")
    print("Source files were not deleted. Filebase keys are prefixed by source bucket name.")


if __name__ == "__main__":
    try:
        main()
    except (
        FileNotFoundError,
        ValueError,
        RuntimeError,
        HTTPError,
        BotoCoreError,
        ClientError,
    ) as error:
        print(f"Migration failed: {error}", file=sys.stderr)
        sys.exit(1)
