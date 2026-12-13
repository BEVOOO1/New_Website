import json
import os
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


COLLECTION_COLUMNS = {
    "design": {
        "id", "title", "category", "description", "image", "date", "featured",
        "tags", "sort_order",
    },
    "video": {
        "id", "title", "category", "description", "embed_url", "thumbnail",
        "duration", "date", "featured", "tags", "links", "sort_order",
    },
    "violin": {
        "id", "title", "composer", "type", "description", "media_url", "date",
        "featured", "sort_order",
    },
    "projects": {
        "id", "title", "subtitle", "icon", "status", "status_label",
        "description", "tech_stack", "features", "links", "images", "pdfs",
        "extra_links", "date", "featured", "sort_order",
    },
    "competitions": {
        "id", "title", "scope", "icon", "year", "outcome", "description",
        "learned", "featured", "sort_order",
    },
    "blog": {
        "id", "title", "category", "date", "excerpt", "content", "featured",
        "tags", "sort_order",
    },
}


def _database_request(method, table, filter_query="", body=None):
    base_url = os.environ.get("SUPABASE_URL", "").rstrip("/")
    service_key = os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "")
    if not base_url or not service_key:
        raise RuntimeError("Database admin access is not configured.")

    headers = {
        "apikey": service_key,
        "Authorization": "Bearer " + service_key,
        "Prefer": "return=representation",
    }
    data = None
    if body is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(body, separators=(",", ":")).encode("utf-8")
    url = f"{base_url}/rest/v1/{table}"
    if filter_query:
        url += "?" + filter_query

    request = Request(url, data=data, headers=headers, method=method)
    try:
        with urlopen(request, timeout=30) as response:
            raw = response.read()
        return json.loads(raw) if raw else None
    except HTTPError as error:
        error.read()
        raise RuntimeError("Supabase rejected the admin write.") from error
    except URLError as error:
        raise RuntimeError("Supabase is temporarily unavailable.") from error


class handler(BaseHTTPRequestHandler):
    def do_POST(self):
        if not require_origin(self):
            return
        if not require_session(self):
            return

        try:
            body = read_json_body(self)
            action = body.get("action")
            collection = body.get("collection")
            if not isinstance(action, str) or action not in ("insert", "update", "delete"):
                raise ApiError(400, "Unsupported database action.")
            if not isinstance(collection, str) or collection not in COLLECTION_COLUMNS:
                raise ApiError(400, "Unsupported content collection.")

            if action == "insert":
                row = body.get("row")
                if not isinstance(row, dict) or not row:
                    raise ApiError(400, "A content row is required.")
                if set(row) - COLLECTION_COLUMNS[collection]:
                    raise ApiError(400, "The content row contains unsupported fields.")
                result = _database_request("POST", collection, body=row)
            else:
                item_id = body.get("id")
                if not isinstance(item_id, str) or not item_id or len(item_id) > 200:
                    raise ApiError(400, "A valid content ID is required.")
                filter_query = "id=eq." + quote(item_id, safe="")
                if action == "update":
                    updates = body.get("updates")
                    if not isinstance(updates, dict) or not updates:
                        raise ApiError(400, "Content updates are required.")
                    if "id" in updates or set(updates) - COLLECTION_COLUMNS[collection]:
                        raise ApiError(400, "The updates contain unsupported fields.")
                    result = _database_request(
                        "PATCH", collection, filter_query=filter_query, body=updates
                    )
                else:
                    result = _database_request(
                        "DELETE", collection, filter_query=filter_query
                    )
            send_json(self, 200, {"data": result})
        except ApiError as error:
            send_json(self, error.status, {"error": str(error)})
        except RuntimeError:
            send_json(self, 502, {"error": "The database write failed."})

    def log_message(self, format, *args):
        return
