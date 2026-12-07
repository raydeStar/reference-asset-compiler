"""Acquire a single-image geometry candidate through Meshy API v2."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import shutil
import struct
import time
from http.client import HTTPException
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.parse import quote, urlsplit
from urllib.request import Request, urlopen

from reference_asset_compiler import __version__
from reference_asset_compiler.io import sha256_file, write_json

ADAPTER = "meshy"
API = "https://api.meshy.ai/openapi/v2"
USER_AGENT = "reference-asset-compiler/" + __version__
PARAMETERS = {
    "ai_model": "latest",
    "should_texture": False,
    "should_remesh": False,
    "image_enhancement": False,
    "target_formats": ["glb"],
}
IMAGE_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}
MAX_IMAGE_BYTES = 20_000_000
TASK_TIMEOUT = 600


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
            retry_after = response.headers.get("Retry-After", "")
    except HTTPError as error:
        raise RuntimeError("Meshy API request failed (HTTP {0})".format(error.code)) from None
    except (HTTPException, OSError, ValueError):
        raise RuntimeError("Meshy API request failed or returned invalid JSON") from None
    if not isinstance(task, dict):
        raise RuntimeError("Meshy API did not return a task object")
    return task, max(1, int(retry_after)) if retry_after.isascii() and retry_after.isdecimal() else 5


def download_glb(url: str | None, candidate: Path) -> None:
    if not isinstance(url, str) or urlsplit(url).scheme != "https":
        raise RuntimeError("Meshy task did not return an HTTPS GLB URL")
    temporary = candidate.with_suffix(".part")
    request = Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urlopen(request, timeout=60) as response, temporary.open("xb") as stream:
            shutil.copyfileobj(response, stream)
    except (HTTPException, OSError, ValueError):
        raise RuntimeError("Meshy GLB download failed") from None
    with temporary.open("rb") as stream:
        header = stream.read(12)
    if (len(header) != 12 or header[:4] != b"glTF"
            or struct.unpack("<II", header[4:]) != (2, temporary.stat().st_size)):
        raise RuntimeError("Meshy download is not a complete GLB 2.0 file")
    temporary.replace(candidate)


def run_candidate(
    source: Path, source_hash: str, request: Path, candidate: Path, receipt: Path,
) -> None:
    key = os.environ.get("MESHY_API_KEY", "").strip()
    if not key:
        raise ValueError("set MESHY_API_KEY to use Meshy geometry")
    mime = IMAGE_TYPES.get(source.suffix.lower())
    if not mime:
        raise ValueError("Meshy geometry requires a PNG, JPEG, or WebP reference")
    with source.open("rb") as stream:
        image = stream.read(MAX_IMAGE_BYTES + 1)
    if not image or len(image) > MAX_IMAGE_BYTES:
        raise ValueError("Meshy geometry requires a nonempty reference of at most 20 MB")
    if hashlib.sha256(image).hexdigest() != source_hash:
        raise ValueError("Meshy reference does not match the immutable source hash")

    request_hash = sha256_file(request)
    candidate.parent.mkdir(parents=True, exist_ok=False)
    task, delay = api_task("/image-to-3d", key, {
        **PARAMETERS,
        "image_url": "data:{0};base64,{1}".format(mime, base64.b64encode(image).decode("ascii")),
    })
    task_id = task.get("id")
    if not isinstance(task_id, str) or not task_id:
        raise RuntimeError("Meshy did not return a task ID")
    print("[OPERATOR] Meshy geometry task {0}".format(task_id), flush=True)
    deadline = time.monotonic() + TASK_TIMEOUT
    while task.get("status") in {"PENDING", "IN_PROGRESS"}:
        if time.monotonic() + delay >= deadline:
            raise RuntimeError("Meshy task {0} did not finish before the timeout".format(task_id))
        time.sleep(delay)
        task, delay = api_task("/tasks/" + quote(task_id, safe=""), key)

    status = task.get("status")
    if status in {"FAILED", "CANCELED"}:
        raise RuntimeError("Meshy geometry task {0} ended with {1}".format(task_id, status))
    if status != "SUCCEEDED":
        raise RuntimeError("Meshy geometry task {0} returned an unknown status".format(task_id))
    output = task.get("output") or {}
    download_glb((output.get("model_urls") or {}).get("glb"), candidate)
    write_json(receipt, {
        "schema": "reference-asset-compiler.geometry-candidate.v1",
        "adapter": ADAPTER,
        "ok": True,
        "mode": "single_view",
        "image_sha256": source_hash,
        "source_image_sha256": source_hash,
        "candidate_sha256": sha256_file(candidate),
        "request_sha256": request_hash,
        "parameters": PARAMETERS,
        "task_id": task_id,
        "consumed_credits": task.get("consumed_credits"),
        "status": "candidate -- not approved, not an asset",
    })
