__version__ = "0.1.0"


def fenced_json_blocks(text: str) -> list[str]:
    blocks = []
    pos = 0
    while True:
        start = text.find("```json", pos)
        if start == -1:
            return blocks
        body_start = text.find("\n", start)
        if body_start == -1:
            return blocks
        end = text.find("```", body_start)
        if end == -1:
            return blocks
        blocks.append(text[body_start + 1 : end])
        pos = end + 3
