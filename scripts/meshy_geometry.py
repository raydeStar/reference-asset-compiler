"""Acquire a single-image geometry candidate through Meshy API v2."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import struct
import tempfile
import time
from datetime import datetime, timezone
from http.client import HTTPException
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.parse import quote, urlsplit
from urllib.request import Request, urlopen

from reference_asset_compiler import __version__
from reference_asset_compiler.io import read_json, sha256_file, write_json

ADAPTER = "meshy"
API = "https://api.meshy.ai/openapi/v2"
USER_AGENT = "reference-asset-compiler/" + __version__
ATTEMPT_SCHEMA = "reference-asset-compiler.meshy-attempt.v1"
PARAMETERS = {
    "ai_model": "meshy-7.5",
    "should_texture": False,
    "should_remesh": False,
    "image_enhancement": False,
    "target_formats": ["glb"],
}
IMAGE_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}
MAX_IMAGE_BYTES = 20_000_000
MAX_GLB_BYTES = 256 * 1024 * 1024
TASK_TIMEOUT = 600
POLL_RETRIES = 3


class TransientAPIError(RuntimeError):
    def __init__(self, message: str, retry_after: int | None = None):
        super().__init__(message)
        self.retry_after = retry_after


class RejectedAPIRequest(RuntimeError):
    pass


def validate_model(model: str) -> str:
    cleaned = model.strip() if isinstance(model, str) else ""
    if not cleaned or cleaned == "latest" or cleaned.endswith("-latest"):
        raise ValueError(
            "Meshy model must be a pinned version, not an alias like 'latest'"
        )
    return cleaned


def retry_after_seconds(value: str) -> int | None:
    return max(1, int(value)) if value.isascii() and value.isdecimal() else None


def api_task(
    path: str, key: str, payload: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], int]:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    request = Request(API + path, data=data, headers={
        "Content-Type": "application/json", "User-Agent": USER_AGENT,
    })
    request.add_unredirected_header("Authorization", "Bearer " + key)
    try:
        with urlopen(request, timeout=30) as response:
            task = json.load(response)
            retry_after = retry_after_seconds(response.headers.get("Retry-After", ""))
    except HTTPError as error:
        message = "Meshy API request failed (HTTP {0})".format(error.code)
        if error.code == 429 or 500 <= error.code < 600:
            delay = retry_after_seconds(error.headers.get("Retry-After", "")) if error.headers else None
            raise TransientAPIError(message, delay) from None
        if 400 <= error.code < 500 and error.code != 408:
            raise RejectedAPIRequest(message) from None
        raise RuntimeError(message) from None
    except (HTTPException, OSError):
        raise TransientAPIError("Meshy API connection failed") from None
    except ValueError:
        raise RuntimeError("Meshy API returned invalid JSON") from None
    if not isinstance(task, dict):
        raise RuntimeError("Meshy API did not return a task object")
    return task, retry_after or 5


def poll_task(task_id: str, key: str, delay: int) -> dict[str, Any]:
    deadline = time.monotonic() + TASK_TIMEOUT
    path = "/tasks/" + quote(task_id, safe="")
    failures = 0
    while True:
        if time.monotonic() + delay >= deadline:
            raise RuntimeError("Meshy task {0} did not finish before the timeout".format(task_id))
        if delay:
            time.sleep(delay)
        try:
            task, delay = api_task(path, key)
        except TransientAPIError as error:
            if failures >= POLL_RETRIES:
                raise
            failures += 1
            delay = max(2 ** failures, error.retry_after or 0)
            continue
        if task.get("status") not in {"PENDING", "IN_PROGRESS"}:
            return task
        failures = 0


def download_glb(url: str | None, candidate: Path) -> None:
    if not isinstance(url, str) or urlsplit(url).scheme != "https":
        raise RuntimeError("Meshy task did not return an HTTPS GLB URL")
    temporary = None
    request = Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urlopen(request, timeout=60) as response:
            with tempfile.NamedTemporaryFile(dir=candidate.parent, suffix=".part",
                                             delete=False) as stream:
                temporary = Path(stream.name)
                size = 0
                while chunk := response.read(min(1024 * 1024, MAX_GLB_BYTES - size + 1)):
                    size += len(chunk)
                    if size > MAX_GLB_BYTES:
                        raise RuntimeError("Meshy GLB download exceeds the size limit")
                    stream.write(chunk)
        with temporary.open("rb") as stream:
            header = stream.read(12)
        if (len(header) != 12 or header[:4] != b"glTF"
                or struct.unpack("<II", header[4:]) != (2, size)):
            raise RuntimeError("Meshy download is not a complete GLB 2.0 file")
        temporary.replace(candidate)
    except (HTTPException, OSError, ValueError):
        raise RuntimeError("Meshy GLB download failed") from None
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def image_data(source: Path, source_hash: str) -> str:
    mime = IMAGE_TYPES.get(source.suffix.lower())
    if not mime:
        raise ValueError("Meshy geometry requires a PNG, JPEG, or WebP reference")
    with source.open("rb") as stream:
        image = stream.read(MAX_IMAGE_BYTES + 1)
    if not image or len(image) > MAX_IMAGE_BYTES:
        raise ValueError("Meshy geometry requires a nonempty reference of at most 20 MB")
    if hashlib.sha256(image).hexdigest() != source_hash:
        raise ValueError("Meshy reference does not match the immutable source hash")
    return "data:{0};base64,{1}".format(mime, base64.b64encode(image).decode("ascii"))


def run_candidate(
    source: Path, source_hash: str, request: Path, candidate: Path, receipt: Path,
) -> None:
    attempt_path = candidate.parent / "attempt.json"
    request_hash = sha256_file(request)
    parameters = read_json(request)["parameters"]
    task_id = None
    attempt = {}
    if candidate.parent.exists():
        if attempt_path.is_file():
            attempt = read_json(attempt_path)
            if (attempt.get("schema") != ATTEMPT_SCHEMA
                    or attempt.get("request_sha256") != request_hash):
                raise ValueError("retained Meshy attempt no longer matches its request")
            task_id = attempt.get("task_id")
        if (not ((isinstance(task_id, str) and task_id) or attempt.get("submit_rejected") is True)
                or attempt.get("task_status") in {"FAILED", "CANCELED"}):
            raise ValueError("geometry attempt is partial and cannot be resumed; "
                             "check attempt.json before choosing a new --attempt")

    key = os.environ.get("MESHY_API_KEY", "").strip()
    if not key:
        raise ValueError("set MESHY_API_KEY to use Meshy geometry")
    if not task_id:
        validate_model(parameters.get("ai_model", ""))
        payload = {**parameters, "image_url": image_data(source, source_hash)}
        prior_rejections = list(attempt.get("prior_rejections", []))
        if attempt.get("submit_rejected") is True and attempt.get("failure"):
            prior_rejections.append({
                "failed_at": attempt.get("completed_at"),
                "failure": attempt["failure"],
            })
        if not attempt:
            candidate.parent.mkdir(parents=True, exist_ok=False)
        attempt = {
            "schema": ATTEMPT_SCHEMA,
            "started_at": datetime.now(timezone.utc).isoformat(),
            "request_sha256": request_hash,
        }
        if prior_rejections:
            attempt["prior_rejections"] = prior_rejections
    attempt.pop("completed_at", None)
    attempt.pop("failure", None)
    attempt.pop("submit_rejected", None)
    attempt["status"] = "running"
    write_json(attempt_path, attempt)
    try:
        if task_id:
            task = poll_task(task_id, key, 0)
        else:
            try:
                task, delay = api_task("/image-to-3d", key, payload)
            except RejectedAPIRequest:
                attempt["submit_rejected"] = True
                raise
            task_id = task.get("id")
            if not isinstance(task_id, str) or not task_id:
                raise RuntimeError("Meshy did not return a task ID")
            attempt["task_id"] = task_id
            write_json(attempt_path, attempt)
            print("[OPERATOR] Meshy geometry task {0}".format(task_id), flush=True)
            if task.get("status") in {"PENDING", "IN_PROGRESS"}:
                task = poll_task(task_id, key, delay)

        status = task.get("status")
        attempt["task_status"] = status
        attempt["task_error"] = task.get("task_error")
        attempt["consumed_credits"] = task.get("consumed_credits")
        if status in {"FAILED", "CANCELED"}:
            raise RuntimeError("Meshy geometry task {0} ended with {1}".format(task_id, status))
        if status != "SUCCEEDED":
            raise RuntimeError("Meshy geometry task {0} returned an unknown status".format(task_id))
        output = task.get("output")
        model_urls = output.get("model_urls") if isinstance(output, dict) else None
        download_glb(model_urls.get("glb") if isinstance(model_urls, dict) else None, candidate)
        candidate_hash = sha256_file(candidate)
        attempt.update(status="succeeded", candidate_sha256=candidate_hash)
        attempt["completed_at"] = datetime.now(timezone.utc).isoformat()
        write_json(attempt_path, attempt)
        write_json(receipt, {
            "schema": "reference-asset-compiler.geometry-candidate.v1",
            "adapter": ADAPTER,
            "ok": True,
            "mode": "single_view",
            "image_sha256": source_hash,
            "source_image_sha256": source_hash,
            "candidate_sha256": candidate_hash,
            "request_sha256": request_hash,
            "parameters": parameters,
            "task_id": task_id,
            "consumed_credits": task.get("consumed_credits"),
            "status": "candidate -- not approved, not an asset",
        })
    except (RuntimeError, OSError, ValueError) as error:
        attempt.update(status="failed", failure=str(error))
        attempt["completed_at"] = datetime.now(timezone.utc).isoformat()
        write_json(attempt_path, attempt)
        raise
