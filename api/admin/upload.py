import json
import os
import re
from http.server import BaseHTTPRequestHandler
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

from lib.admin_auth import (
    ApiError,
    read_json_body,
    require_origin,
    require_session,
    send_json,
)


IMAGE_TYPES = {
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "png": "image/png",
    "webp": "image/webp",
}
AUDIO_TYPES = {
    "mp3": {"audio/mpeg", "audio/mp3"},
    "wav": {"audio/wav", "audio/wave", "audio/x-wav"},
    "m4a": {"audio/mp4", "audio/m4a", "audio/x-m4a"},
    "aac": {"audio/aac"},
    "ogg": {"audio/ogg"},
    "flac": {"audio/flac", "audio/x-flac"},
    "webm": {"audio/webm"},
    "mp4": {"audio/mp4"},
}


def _signed_upload(bucket, path):
    base_url = os.environ.get("SUPABASE_URL", "").rstrip("/")
    service_key = os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "")
    if not base_url or not service_key:
        raise RuntimeError("Storage uploads are not configured.")

    endpoint = (
        f"{base_url}/storage/v1/object/upload/sign/"
        f"{quote(bucket, safe='')}/{quote(path, safe='/')}"
    )
    request = Request(
        endpoint,
        data=b"{}",
        headers={
            "apikey": service_key,
            "Authorization": "Bearer " + service_key,
            "Content-Type": "application/json",
            "x-upsert": "true",
        },
        method="POST",
    )
    try:
        with urlopen(request, timeout=30) as response:
            result = json.load(response)
    except HTTPError as error:
        error.read()
        raise RuntimeError("Supabase could not create an upload URL.") from error
    except URLError as error:
        raise RuntimeError("Supabase Storage is temporarily unavailable.") from error

    token = result.get("token")
    if not isinstance(token, str) or not token:
        raise RuntimeError("Supabase returned an invalid upload token.")
    encoded_bucket = quote(bucket, safe="")
    encoded_path = quote(path, safe="/")
    upload_url = (
        f"{base_url}/storage/v1/object/upload/sign/{encoded_bucket}/"
        f"{encoded_path}?token={quote(token, safe='')}"
    )
    public_url = (
        f"{base_url}/storage/v1/object/public/{encoded_bucket}/{encoded_path}"
    )
    return upload_url, public_url


class handler(BaseHTTPRequestHandler):
    def do_POST(self):
        if not require_origin(self):
            return
        if not require_session(self):
            return

        try:
            body = read_json_body(self, max_bytes=8_192)
            bucket = body.get("bucket")
            path = body.get("path")
            content_type = body.get("contentType")
            if not isinstance(bucket, str) or bucket not in ("images", "audio"):
                raise ApiError(400, "Unsupported upload bucket.")
            if (
                not isinstance(path, str)
                or "\\" in path
                or ".." in path.split("/")
                or len(path) > 180
                or not re.fullmatch(r"[A-Za-z0-9._/-]+", path)
                or not path.startswith(bucket + "/")
                or len(path.split("/")) != 2
            ):
                raise ApiError(400, "Invalid upload path.")

            extension = path.rsplit(".", 1)[-1].lower() if "." in path else ""
            if bucket == "images":
                if IMAGE_TYPES.get(extension) != content_type:
                    raise ApiError(400, "Image type does not match the file extension.")
            elif (
                not isinstance(content_type, str)
                or content_type not in AUDIO_TYPES.get(extension, set())
            ):
                raise ApiError(400, "Unsupported audio type.")

            object_path = path[len(bucket) + 1:]
            upload_url, public_url = _signed_upload(bucket, object_path)
            send_json(self, 200, {"uploadUrl": upload_url, "publicUrl": public_url})
        except ApiError as error:
            send_json(self, error.status, {"error": str(error)})
        except RuntimeError:
            send_json(self, 502, {"error": "A secure upload URL could not be created."})

    def log_message(self, format, *args):
        return
