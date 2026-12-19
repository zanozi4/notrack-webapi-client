import json
import os
import sys
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

# allow running as `python src/server.py` from project root
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from src.notrack_client import NotrackClient, NotrackError, DEFAULT_MODEL, DEFAULT_MODE, DEFAULT_PERSONA, DEFAULT_MAX_TURNS

HOST = os.environ.get("HOST", "127.0.0.1")
PORT = int(os.environ.get("PORT", "8787"))
SESSION_PATH = os.environ.get("NOTRACK_SESSION", os.path.join(ROOT, "data", "session.json"))

client = NotrackClient(session_path=SESSION_PATH)


def json_bytes(obj, status=200):
    return status, json.dumps(obj, ensure_ascii=False, indent=2).encode("utf-8")


class Handler(BaseHTTPRequestHandler):
    server_version = "NotrackProxy/1.0"

    def _cors(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, PATCH, DELETE, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization")
        self.send_header("Access-Control-Max-Age", "86400")

    def _send_json(self, obj, status=200):
        body = json.dumps(obj, ensure_ascii=False, indent=2).encode("utf-8")
        self.send_response(status)
        self._cors()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_error_json(self, status, message, details=None):
        payload = {"ok": False, "error": message}
        if details is not None:
            payload["details"] = details
        self._send_json(payload, status=status)

    def _read_json(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        if not raw:
            return {}
        try:
            return json.loads(raw.decode("utf-8"))
        except Exception as e:
            raise ValueError(f"Invalid JSON body: {e}")

    def log_message(self, fmt, *args):
        # quieter, single-line
        sys.stderr.write("[proxy] " + (fmt % args) + "\n")

    def do_OPTIONS(self):
        self.send_response(204)
        self._cors()
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        try:
            parsed = urlparse(self.path)
            path = parsed.path.rstrip("/") or "/"
            qs = parse_qs(parsed.query)

            if path in ("/", "/health"):
                return self._send_json({
                    "ok": True,
                    "service": "notrackai-webapi-proxy",
                    "base_url": client.base_url,
                    "session_user_id": client.user_id,
                    "endpoints": {
                        "list_chats": "GET /chats",
                        "create_chat": "POST /chats  {message, model?, mode?, persona?, max_turns?, instructions?}",
                        "get_chat": "GET /chats/{chat_id}?limit=50",
                        "list_messages": "GET /chats/{chat_id}/messages?limit=50",
                        "send_message": "POST /chats/{chat_id}/messages  {message, model?, mode?, persona?, max_turns?}",
                        "regenerate_last": "POST /chats/{chat_id}/regenerate  {}",
                        "edit_user_message": "PUT/PATCH /chats/{chat_id}/messages/{message_id}  {message}",
                        "delete_chat": "DELETE /chats/{chat_id}",
                    }
                })

            # /chats or /api/chats
            if path in ("/chats", "/api/chats"):
                data = client.list_chats()
                return self._send_json({"ok": True, "data": data})

            # /chats/{id} or /chats/{id}/messages
            parts = [p for p in path.split("/") if p]
            # strip leading "api"
            if parts and parts[0] == "api":
                parts = parts[1:]

            if len(parts) == 2 and parts[0] == "chats":
                chat_id = parts[1]
                limit = int((qs.get("limit") or ["50"])[0])
                data = client.get_chat(chat_id, limit=limit)
                return self._send_json({"ok": True, "data": data})

            if len(parts) == 3 and parts[0] == "chats" and parts[2] == "messages":
                chat_id = parts[1]
                limit = int((qs.get("limit") or ["50"])[0])
                data = client.get_chat(chat_id, limit=limit)
                # convenience: also expose flat messages
                messages = data.get("messages") if isinstance(data, dict) else None
                return self._send_json({"ok": True, "chat_id": chat_id, "data": data, "messages": messages})

            return self._send_error_json(404, "Not found", {"path": path})

        except NotrackError as e:
            return self._send_error_json(e.status or 502, str(e), e.payload)
        except ValueError as e:
            return self._send_error_json(400, str(e))
        except Exception as e:
            traceback.print_exc()
            return self._send_error_json(500, "Internal error", str(e))

    def do_POST(self):
        try:
            parsed = urlparse(self.path)
            path = parsed.path.rstrip("/") or "/"
            body = self._read_json()

            parts = [p for p in path.split("/") if p]
            if parts and parts[0] == "api":
                parts = parts[1:]

            # POST /chats  -> create chat (send first message)
            if len(parts) == 1 and parts[0] == "chats":
                message = body.get("message") or body.get("text") or body.get("user_input")
                if not message:
                    return self._send_error_json(400, "Field 'message' is required")
                result = client.send_message(
                    message=message,
                    chat_id=None,
                    model=body.get("model", DEFAULT_MODEL),
                    mode=body.get("mode", DEFAULT_MODE),
                    persona=body.get("persona", DEFAULT_PERSONA),
                    max_turns=body.get("max_turns", DEFAULT_MAX_TURNS),
                    instructions=body.get("instructions"),
                    timeout=int(body.get("timeout", 180)),
                )
                status = 200 if result.get("ok") else 502
                return self._send_json(result, status=status)

            # POST /chats/{id}/messages -> send message
            if len(parts) == 3 and parts[0] == "chats" and parts[2] == "messages":
                chat_id = parts[1]
                message = body.get("message") or body.get("text") or body.get("user_input")
                if not message:
                    return self._send_error_json(400, "Field 'message' is required")
                result = client.send_message(
                    message=message,
                    chat_id=chat_id,
                    model=body.get("model", DEFAULT_MODEL),
                    mode=body.get("mode", DEFAULT_MODE),
                    persona=body.get("persona", DEFAULT_PERSONA),
                    max_turns=body.get("max_turns", DEFAULT_MAX_TURNS),
                    timeout=int(body.get("timeout", 180)),
                    regenerate=bool(body.get("regenerate", False)),
                    edit=bool(body.get("edit", False)),
                    edit_mid=body.get("edit_mid") or body.get("message_id"),
                )
                status = 200 if result.get("ok") else 502
                return self._send_json(result, status=status)

            # POST /chats/{id}/regenerate -> regenerate last answer
            if len(parts) == 3 and parts[0] == "chats" and parts[2] == "regenerate":
                chat_id = parts[1]
                result = client.regenerate(
                    chat_id=chat_id,
                    prompt=body.get("message") or body.get("text") or body.get("user_input") or "",
                    model=body.get("model", DEFAULT_MODEL),
                    mode=body.get("mode", DEFAULT_MODE),
                    persona=body.get("persona", DEFAULT_PERSONA),
                    max_turns=body.get("max_turns", DEFAULT_MAX_TURNS),
                    timeout=int(body.get("timeout", 180)),
                )
                status = 200 if result.get("ok") else 502
                return self._send_json(result, status=status)

            return self._send_error_json(404, "Not found", {"path": path})

        except NotrackError as e:
            return self._send_error_json(e.status or 502, str(e), e.payload)
        except ValueError as e:
            return self._send_error_json(400, str(e))
        except Exception as e:
            traceback.print_exc()
            return self._send_error_json(500, "Internal error", str(e))

    def do_PUT(self):
        return self._handle_edit()

    def do_PATCH(self):
        return self._handle_edit()

    def _handle_edit(self):
        try:
            parsed = urlparse(self.path)
            path = parsed.path.rstrip("/") or "/"
            body = self._read_json()
            parts = [p for p in path.split("/") if p]
            if parts and parts[0] == "api":
                parts = parts[1:]

            # PUT/PATCH /chats/{chat_id}/messages/{message_id}
            if len(parts) == 4 and parts[0] == "chats" and parts[2] == "messages":
                chat_id = parts[1]
                message_id = parts[3]
                new_text = body.get("message") or body.get("text") or body.get("user_input") or body.get("new_text")
                if not new_text:
                    return self._send_error_json(400, "Field 'message' (new text) is required")
                result = client.edit_message(
                    chat_id=chat_id,
                    message_id=message_id,
                    new_text=new_text,
                    model=body.get("model", DEFAULT_MODEL),
                    mode=body.get("mode", DEFAULT_MODE),
                    persona=body.get("persona", DEFAULT_PERSONA),
                    max_turns=body.get("max_turns", DEFAULT_MAX_TURNS),
                    timeout=int(body.get("timeout", 180)),
                )
                status = 200 if result.get("ok") else 502
                return self._send_json(result, status=status)

            return self._send_error_json(404, "Not found", {"path": path})
        except NotrackError as e:
            return self._send_error_json(e.status or 502, str(e), e.payload)
        except ValueError as e:
            return self._send_error_json(400, str(e))
        except Exception as e:
            traceback.print_exc()
            return self._send_error_json(500, "Internal error", str(e))

    def do_DELETE(self):
        try:
            parsed = urlparse(self.path)
            path = parsed.path.rstrip("/") or "/"
            parts = [p for p in path.split("/") if p]
            if parts and parts[0] == "api":
                parts = parts[1:]

            if len(parts) == 2 and parts[0] == "chats":
                chat_id = parts[1]
                data = client.delete_chat(chat_id)
                return self._send_json({"ok": True, "data": data})

            return self._send_error_json(404, "Not found", {"path": path})
        except NotrackError as e:
            return self._send_error_json(e.status or 502, str(e), e.payload)
        except ValueError as e:
            return self._send_error_json(400, str(e))
        except Exception as e:
            traceback.print_exc()
            return self._send_error_json(500, "Internal error", str(e))


def run(host=HOST, port=PORT):
    server = ThreadingHTTPServer((host, port), Handler)
    print(f"Notrack proxy listening on http://{host}:{port}")
    print(f"Session file: {SESSION_PATH}")
    print("Endpoints: GET /chats, POST /chats, GET /chats/{id}, POST /chats/{id}/messages, DELETE /chats/{id}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping...")
    finally:
        server.server_close()


if __name__ == "__main__":
    run()
