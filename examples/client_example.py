"""
Minimal example: use the client directly (no local HTTP server).
Run: python examples/client_example.py
"""
import os, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from src.notrack_client import NotrackClient

def main():
    client = NotrackClient(session_path=os.path.join(ROOT, "data", "session.json"))

    # 1. Create a new chat (sends first message)
    created = client.create_chat("Привет! Напиши коротко: что ты умеешь?")
    print("Created chat:", created["chat_id"])
    print("Reply:", created["reply"][:300])
    print()

    chat_id = created["chat_id"]

    # 2. Send a follow-up message to the same chat
    reply = client.send_message("А теперь ответь одним словом: ок", chat_id=chat_id)
    print("Follow-up reply:", reply["reply"][:300])
    print()

    # 3. List chats
    chats = client.list_chats()
    print("Chats:", len(chats.get("chats", [])))
    for c in chats.get("chats", [])[:5]:
        print(" -", c.get("chat_id"), "|", c.get("title"))

    # 4. Read chat messages
    detail = client.get_chat(chat_id, limit=50)
    print("\nMessages in chat:")
    for m in detail.get("messages", []):
        role = m.get("speaker") or m.get("type")
        print(f" [{role}] {(m.get('content') or '')[:120]}")

    # 5. Delete chat (uncomment to clean up)
    # print("\nDelete:", client.delete_chat(chat_id))

if __name__ == "__main__":
    main()
