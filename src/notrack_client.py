import json, os, time, uuid, threading
from http.cookiejar import CookieJar, Cookie
from urllib.request import Request, build_opener, HTTPCookieProcessor
from urllib.parse import urlencode, urljoin
from urllib.error import HTTPError, URLError

BASE_URL = "https://notrack.ai"
DEFAULT_MODEL = "gpt-4o-mini"
DEFAULT_PERSONA = "default"
DEFAULT_MODE = "usual"
DEFAULT_MAX_TURNS = 3


class NotrackError(Exception):
    def __init__(self, message, status=None, payload=None):
        super().__init__(message)
        self.status = status
        self.payload = payload


class NotrackClient:
    def __init__(self, base_url=BASE_URL, session_path=None, timeout=120):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.session_path = session_path
        self.cookie_jar = CookieJar()
        self.opener = build_opener(HTTPCookieProcessor(self.cookie_jar))
        self._lock = threading.Lock()
        self.user_id = None
        if session_path:
            self._load_session()

    # ---------------- session persistence ----------------
    def _load_session(self):
        if not self.session_path or not os.path.exists(self.session_path):
            return
        try:
            with open(self.session_path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception:
            return
        self.user_id = data.get("user_id")
        for c in data.get("cookies", []):
            try:
                cookie = Cookie(
                    version=0,
                    name=c["name"],
                    value=c["value"],
                    port=None,
                    port_specified=False,
                    domain=c.get("domain", "notrack.ai"),
                    domain_specified=True,
                    domain_initial_dot=c.get("domain", "").startswith("."),
                    path=c.get("path", "/"),
                    path_specified=True,
                    secure=c.get("secure", True),
                    expires=c.get("expires"),
                    discard=False,
                    comment=None,
                    comment_url=None,
                    rest={"HttpOnly": c.get("httponly", True)},
                    rfc2109=False,
                )
                self.cookie_jar.set_cookie(cookie)
            except Exception:
                continue

    def _save_session(self):
        if not self.session_path:
            return
        os.makedirs(os.path.dirname(self.session_path) or ".", exist_ok=True)
        cookies = []
        for c in self.cookie_jar:
            cookies.append({
                "name": c.name,
                "value": c.value,
                "domain": c.domain,
                "path": c.path,
                "secure": c.secure,
                "expires": c.expires,
                "httponly": bool(c.has_nonstandard_attr("HttpOnly")),
            })
        tmp = self.session_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"user_id": self.user_id, "cookies": cookies, "saved_at": time.time()}, f, ensure_ascii=False, indent=2)
        os.replace(tmp, self.session_path)

    # ---------------- low level http ----------------
    def _headers(self, extra=None):
        h = {
            "accept": "application/json, text/plain, */*",
            "accept-language": "ru-RU,ru;q=0.9,en;q=0.8",
            "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36",
            "origin": self.base_url,
            "referer": self.base_url + "/ru/chat",
        }
        if extra:
            h.update(extra)
        return h

    def _request(self, method, path, params=None, body=None, accept=None, timeout=None):
        url = self.base_url + path
        if params:
            url += ("&" if "?" in url else "?") + urlencode(params)
        data = None
        headers = self._headers()
        if accept:
            headers["accept"] = accept
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["content-type"] = "application/json"
            headers["content-length"] = str(len(data))
        req = Request(url, data=data, headers=headers, method=method)
        try:
            resp = self.opener.open(req, timeout=timeout or self.timeout)
        except HTTPError as e:
            raw = e.read()
            payload = None
            try:
                payload = json.loads(raw.decode("utf-8", errors="replace"))
            except Exception:
                payload = {"raw": raw.decode("utf-8", errors="replace")[:2000]}
            raise NotrackError(f"HTTP {e.code} for {method} {path}", status=e.code, payload=payload)
        except URLError as e:
            raise NotrackError(f"Network error for {method} {path}: {e}")
        raw = resp.read()
        ct = resp.headers.get("content-type", "")
        text = raw.decode("utf-8", errors="replace")
        self._save_session()
        return resp.status, ct, text

    def _request_json(self, method, path, params=None, body=None):
        status, ct, text = self._request(method, path, params=params, body=body, accept="application/json")
        try:
            return json.loads(text)
        except Exception:
            raise NotrackError(f"Non-JSON response (status {status})", status=status, payload={"raw": text[:2000]})

    # ---------------- public API ----------------
    def list_chats(self):
        """Return list of chats for current anonymous session."""
        data = self._request_json("GET", "/api/chats")
        if isinstance(data, dict) and data.get("user_id"):
            self.user_id = data["user_id"]
            self._save_session()
        return data

    def get_chat(self, chat_id, limit=50):
        """Return chat metadata and messages."""
        if not chat_id:
            raise ValueError("chat_id is required")
        return self._request_json("GET", "/api/chat", params={"id": chat_id, "limit": int(limit)})

    def delete_chat(self, chat_id):
        """Delete a chat by id."""
        if not chat_id:
            raise ValueError("chat_id is required")
        status, ct, text = self._request(
            "DELETE",
            "/api/chat",
            params={"id": chat_id},
            accept="application/json",
        )
        try:
            return json.loads(text)
        except Exception:
            return {"ok": status == 200, "status": status, "raw": text[:500]}

    def send_message(self, message, chat_id=None, model=DEFAULT_MODEL, mode=DEFAULT_MODE,
                     persona=DEFAULT_PERSONA, max_turns=DEFAULT_MAX_TURNS, instructions=None,
                     timeout=180, regenerate=False, edit=False, edit_mid=None, via="typed"):
        """
        Send a message to an existing chat or create a new one (chat_id=None).
        Returns a dict with chat_id, reply text, done/error flags, and raw events.

        Extra flags (match notrack web client behavior):
        - regenerate=True: regenerate answer for an existing turn (usually last user message).
        - edit=True + edit_mid=<user_message_id>: replace a specific user message and regenerate from it.
        """
        if not message or not str(message).strip():
            raise ValueError("message is required")
        payload = {
            "user_input": str(message),
            "mode": mode,
            "model": model,
            "persona": persona,
            "max_turns": int(max_turns),
            "chat_id": chat_id,
            "attachments": [],
            "regenerate": bool(regenerate),
            "edit": bool(edit),
            "edit_mid": edit_mid,
            "via": via or "typed",
        }
        if instructions and not chat_id:
            payload["instructions"] = str(instructions)

        status, ct, text = self._request(
            "POST", "/api/dispatch",
            body=payload,
            accept="text/event-stream, application/json, */*",
            timeout=timeout,
        )

        events = self._parse_sse(text)
        result = {
            "ok": True,
            "status": status,
            "chat_id": chat_id,
            "reply": "",
            "events": events,
            "error": None,
        }

        for ev in events:
            et = ev.get("type")
            if et == "chat_meta" and ev.get("chat_id"):
                result["chat_id"] = ev["chat_id"]
            elif et in ("message", "consensus") and ev.get("content"):
                # final message content (prefer last)
                result["reply"] = ev.get("content") or result["reply"]
            elif et == "error":
                result["ok"] = False
                result["error"] = ev.get("message") or ev.get("content") or str(ev)
            elif et == "done":
                pass

        # Fallback: assemble from deltas if no final message event
        if not result["reply"]:
            chunks = []
            for ev in events:
                if ev.get("type") == "delta" and ev.get("chunk"):
                    chunks.append(ev["chunk"])
            if chunks:
                result["reply"] = "".join(chunks)

        # detect HTTP-level error without SSE error event
        if status >= 400 and result["ok"]:
            result["ok"] = False
            result["error"] = f"HTTP {status}"

        return result

    def create_chat(self, message, **kwargs):
        """Convenience: create a new chat by sending the first message."""
        return self.send_message(message, chat_id=None, **kwargs)

    def regenerate(self, chat_id, prompt=None, model=DEFAULT_MODEL, mode=DEFAULT_MODE,
                   persona=DEFAULT_PERSONA, max_turns=DEFAULT_MAX_TURNS, timeout=180):
        """
        Regenerate the last answer in a chat.
        Mirrors web client behavior: sends regenerate=true for the existing turn.
        If prompt is not provided, uses the last user message text from the chat.
        """
        if not chat_id:
            raise ValueError("chat_id is required")
        text = (prompt or "").strip() if isinstance(prompt, str) else ""
        if not text:
            # Web UI regenerates using the last user question; fetch it for fidelity.
            detail = self.get_chat(chat_id, limit=100)
            messages = detail.get("messages", []) if isinstance(detail, dict) else []
            for m in reversed(messages):
                if m.get("type") == "user" and (m.get("content") or "").strip():
                    text = m["content"]
                    break
        if not text:
            text = "regenerate"
        return self.send_message(
            message=text,
            chat_id=chat_id,
            model=model,
            mode=mode,
            persona=persona,
            max_turns=max_turns,
            timeout=timeout,
            regenerate=True,
            via="typed",
        )

    def edit_message(self, chat_id, message_id, new_text, model=DEFAULT_MODEL, mode=DEFAULT_MODE,
                     persona=DEFAULT_PERSONA, max_turns=DEFAULT_MAX_TURNS, timeout=180):
        """
        Edit a specific user message in a chat and regenerate from that point.
        `message_id` must be the id of a user message (from get_chat()).
        """
        if not chat_id:
            raise ValueError("chat_id is required")
        if not message_id:
            raise ValueError("message_id is required")
        if not new_text or not str(new_text).strip():
            raise ValueError("new_text is required")
        return self.send_message(
            message=new_text,
            chat_id=chat_id,
            model=model,
            mode=mode,
            persona=persona,
            max_turns=max_turns,
            timeout=timeout,
            edit=True,
            edit_mid=message_id,
            via="typed",
        )

    @staticmethod
    def _parse_sse(text):
        events = []
        # SSE blocks separated by blank line
        for block in text.replace("\r\n", "\n").split("\n\n"):
            block = block.strip()
            if not block:
                continue
            data_lines = []
            for line in block.split("\n"):
                if line.startswith("data:"):
                    data_lines.append(line[5:].lstrip())
            if not data_lines:
                continue
            data = "\n".join(data_lines).strip()
            if not data or data == "[DONE]":
                continue
            try:
                events.append(json.loads(data))
            except Exception:
                events.append({"type": "raw", "data": data[:2000]})
        return events
