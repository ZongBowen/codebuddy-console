"""检查 AGENTS.md、docs 和 specs 中的本地 Markdown 链接与标题。"""

import re
from pathlib import Path
from urllib.parse import unquote, urlsplit

from markdown_it import MarkdownIt

ROOT = Path(__file__).resolve().parents[3]
MARKDOWN = MarkdownIt().enable("table")


def parse_document(path: Path) -> tuple[set[str], list[tuple[int, str]]]:
    tokens = MARKDOWN.parse(path.read_text(encoding="utf-8"))
    anchors: set[str] = set()
    links: list[tuple[int, str]] = []
    for index, token in enumerate(tokens):
        if token.type != "inline" or not token.children:
            continue
        if index and tokens[index - 1].type == "heading_open":
            title = "".join(child.content for child in token.children)
            slug = re.sub(r"[^\w -]", "", title.lower()).replace(" ", "-")
            anchor = slug
            suffix = 0
            while anchor in anchors:
                suffix += 1
                anchor = f"{slug}-{suffix}"
            anchors.add(anchor)
        for child in token.children:
            if child.type in {"link_open", "image"}:
                target = child.attrGet("href" if child.type == "link_open" else "src")
                if isinstance(target, str):
                    links.append((token.map[0] + 1 if token.map else 1, target))
    return anchors, links


def check_docs(root: Path) -> list[str]:
    sources = [root / "AGENTS.md", *(root / "docs").rglob("*.md"), *(root / "specs").rglob("*.md")]
    documents = {path: parse_document(path) for path in sorted(sources)}
    errors = []
    for source, (_, links) in documents.items():
        for line, link in links:
            url = urlsplit(link)
            if url.scheme or url.netloc:
                continue
            path = (source.parent / unquote(url.path)).resolve() if url.path else source
            location = f"{source.relative_to(root)}:{line} {link}"
            if not path.is_relative_to(root) or not path.exists():
                errors.append(f"{location} 目标不存在或超出仓库")
            elif url.fragment and path.suffix == ".md":
                anchors = documents[path][0] if path in documents else parse_document(path)[0]
                if unquote(url.fragment) not in anchors:
                    errors.append(f"{location} 标题锚点不存在")
    return errors


if __name__ == "__main__":
    if errors := check_docs(ROOT):
        raise SystemExit("\n".join(errors))
    print("AGENTS.md、docs/、specs/ 的相对链接和标题锚点检查通过")
