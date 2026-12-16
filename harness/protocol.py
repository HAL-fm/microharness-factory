"""The wire contract with the agent container.

`input` arrives as a list of messages, each message a list of MCP content blocks:

    [[{"type": "text", "text": "hello"}], ...]

The harness returns a list of items; one `assistant_text_content` is the reply.
"""


def normalize(items):
    """Flatten the container's input into canonical messages."""
    messages = []
    for message in items or []:
        blocks = message if isinstance(message, list) else [message]
        texts = []
        for block in blocks:
            if not isinstance(block, dict):
                continue
            kind = block.get("type")
            if kind == "text" and block.get("text"):
                texts.append(block["text"])
            elif kind == "resource" and isinstance(block.get("resource"), dict):
                texts.append(str(block["resource"].get("text") or ""))
            elif kind in ("image", "audio", "resource_link"):
                texts.append("[%s block omitted: this harness is text-only]" % kind)
        if texts:
            messages.append({"role": "user", "content": "\n".join(texts)})
    return messages


def latest_user_text(items):
    for message in reversed(normalize(items)):
        if message["content"].strip():
            return message["content"]
    return ""


def reply(text):
    return [{"type": "assistant_text_content", "text": text}]
