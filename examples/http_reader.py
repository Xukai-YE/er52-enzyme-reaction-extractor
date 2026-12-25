"""Opt-in Chat Completions adapter. Sends the selected view only to an explicitly configured URL."""

import base64
import hashlib
import json
import mimetypes
import os
from pathlib import Path
import sys
import urllib.parse
import urllib.request


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def read(path):
    return json.loads(path.read_bytes())


def build(view, model):
    text = (view / "request.txt").read_bytes()
    record = read(view / "receipt.json")
    packet = read(view / "packet.json")
    if record["action"] != "read" or record["scope_only"]:
        raise ValueError("No authorized view")
    for file, key in (
        ("packet.json", "packet"),
        ("schema.json", "schema_file"),
        ("request.txt", "prompt"),
    ):
        if hashlib.sha256((view / file).read_bytes()).hexdigest() != record[key]:
            raise ValueError("Prepared view changed")
    content = [{"type": "text", "text": text.decode("utf8")}]
    for path, info in zip(packet["images"], packet["coverage"]["images"], strict=True):
        path = Path(path).resolve(strict=True)
        if not path.is_relative_to(view):
            raise ValueError("Unexpected image location")
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != info["sha256"]:
            raise ValueError("Image changed")
        kind = mimetypes.guess_type(path.name)[0]
        if kind not in ("image/jpeg", "image/png", "image/webp"):
            raise ValueError("Unsupported image type")
        url = "data:" + kind + ";base64," + base64.b64encode(raw).decode("ascii")
        content.append({"type": "image_url", "image_url": {"url": url}})
    return dict(
        model=model,
        messages=[dict(role="user", content=content)],
        response_format=dict(
            type="json_schema",
            json_schema=dict(name="paper", strict=True, schema=read(view / "schema.json")),
        ),
    )


def main(view, answer):
    endpoint = os.environ["ER52_CHAT_URL"]
    url = urllib.parse.urlsplit(endpoint)
    if not url.hostname or url.username or url.password or url.fragment or url.query:
        raise ValueError("Supply a full endpoint URL without credentials or query strings")
    if url.scheme != "https" and not (
        url.scheme == "http" and url.hostname in ("127.0.0.1", "::1", "localhost")
    ):
        raise ValueError("Expected HTTPS, except for a local loopback server")
    if answer.exists():
        raise ValueError("Answer already exists")
    request = build(view, os.environ["ER52_MODEL"])
    headers = {"Content-Type": "application/json"}
    if os.environ.get("ER52_API_KEY"):
        headers["Authorization"] = "Bearer " + os.environ["ER52_API_KEY"]
    req = urllib.request.Request(endpoint, data=json.dumps(request).encode(), headers=headers)
    opener = urllib.request.build_opener(NoRedirect)
    with opener.open(req, timeout=600) as stream:
        reply = json.load(stream)
    choice = reply["choices"][0]
    if choice.get("finish_reason") not in ("stop", None) or choice["message"].get("refusal"):
        raise ValueError("Incomplete or declined model answer")
    obj = json.loads(choice["message"]["content"])
    with answer.open("x", encoding="utf8") as out:
        json.dump(obj, out, ensure_ascii=False, allow_nan=False)
    if "usage" in reply:
        with answer.with_suffix(".usage.json").open("x", encoding="utf8") as out:
            json.dump(reply["usage"], out)


if __name__ == "__main__":
    try:
        main(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve())
    except Exception as error:
        sys.exit("Reader failed (" + type(error).__name__ + "). No retry.")
