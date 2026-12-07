"""Generate the site's trusted Help content from the editable source of the PDF.

Run from any directory. This reads only the committed guide HTML/PDF and writes
frontend build assets, so the frontend container needs no repository filesystem.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from html import escape
from html.parser import HTMLParser
from pathlib import Path

VOID = {"br", "hr", "img", "input", "meta", "link"}


@dataclass
class Node:
    tag: str
    attrs: dict[str, str] = field(default_factory=dict)
    children: list[Node | str] = field(default_factory=list)


def plain(node: Node | str) -> str:
    return node if isinstance(node, str) else " ".join(plain(c) for c in node.children)


def text(node: Node | str) -> str:
    return " ".join(plain(node).split())


def render(node: Node | str) -> str:
    if isinstance(node, str):
        return escape(node)
    assert node.tag not in {"script", "style", "iframe", "object", "embed"}, (
        "Unexpected active guide content"
    )
    attrs = dict(node.attrs)
    assert not any(key.lower().startswith("on") for key in attrs), (
        "Unexpected event handler"
    )
    if node.tag == "a":
        href = attrs.get("href", "")
        assert href.startswith(("https://", "#")), "Unexpected guide link"
        if href.startswith("https://"):
            attrs.update(target="_blank", rel="noopener noreferrer")
    # Page headings are supplied by React; preserve subordinate content hierarchy.
    tag = "h4" if node.tag == "h3" else node.tag
    attributes = "".join(
        f' {key}="{escape(value, quote=True)}"' for key, value in attrs.items()
    )
    html = f"<{tag}{attributes}>"
    if node.tag not in VOID:
        html += "".join(render(c) for c in node.children) + f"</{tag}>"
    return f'<div class="help-table">{html}</div>' if tag == "table" else html


class GuideParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = Node("root")
        self.stack = [self.root]
        self.sections: list[Node] = []

    def handle_starttag(self, tag, attrs):
        node = Node(tag, {key: value or "" for key, value in attrs})
        self.stack[-1].children.append(node)
        if tag == "section":
            self.sections.append(node)
        if tag not in VOID:
            self.stack.append(node)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in VOID:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        assert self.stack[-1].tag == tag, f"Unbalanced guide HTML: {tag}"
        self.stack.pop()

    def handle_data(self, data):
        self.stack[-1].children.append(data)


def descendants(node):
    for child in node.children:
        if isinstance(child, Node):
            yield child
            yield from descendants(child)


def main():
    root = Path(__file__).resolve().parents[1]
    source = root / "documentation/kube-platfrom.html"
    pdf = (root / "documentation/kube-platfrom.pdf").read_bytes()
    parser = GuideParser()
    parser.feed(source.read_text())
    toc = next(s for s in parser.sections if s.attrs.get("id") == "contents")
    titles = {n.attrs["href"][1:]: text(n) for n in descendants(toc) if n.tag == "a"}
    chapters = []
    for section in parser.sections:
        identifier = section.attrs["id"]
        if identifier in {"cover", "contents"}:
            continue
        parts = []
        title = "Overview"
        nodes: list[Node | str] = []

        def finish(identifier, parts, title, nodes):
            if not any(text(n) for n in nodes):
                return
            slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")
            parts.append(
                {
                    "id": f"{identifier}-{len(parts) + 1}-{slug}",
                    "title": title,
                    "html": "".join(render(n) for n in nodes),
                    "text": " ".join(text(n) for n in nodes if text(n)),
                }
            )

        heading = next(
            n for n in section.children if isinstance(n, Node) and n.tag == "h1"
        )
        for node in section.children:
            if isinstance(node, Node) and (
                node.tag == "h1" or "eyebrow" in node.attrs.get("class", "").split()
            ):
                continue
            if isinstance(node, Node) and node.tag == "h2":
                finish(identifier, parts, title, nodes)
                title, nodes = text(node), []
            else:
                nodes.append(node)
        finish(identifier, parts, title, nodes)
        chapters.append(
            {
                "id": identifier,
                "title": titles[identifier].replace(
                    "HA for", "High availability (HA) for"
                ),
                "subtitle": text(heading),
                "parts": parts,
            }
        )
    assert len(chapters) == 23 and len({c["id"] for c in chapters}) == 23
    cover = next(s for s in parser.sections if s.attrs.get("id") == "cover")
    date = (
        next(text(n) for n in descendants(cover) if n.attrs.get("class") == "eyebrow")
        .split("·")[-1]
        .strip()
    )
    result = {
        "snapshot": date,
        "source": "documentation/kube-platfrom.html",
        "sourceSha256": hashlib.sha256(source.read_bytes()).hexdigest(),
        "pdfSha256": hashlib.sha256(pdf).hexdigest(),
        "chapters": chapters,
    }
    output = root / "frontend/features/help/guide.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    public = root / "frontend/public/help/kube-platfrom.pdf"
    public.parent.mkdir(parents=True, exist_ok=True)
    public.write_bytes(pdf)
    print(
        f"Generated {len(chapters)} Help topics and {sum(len(c['parts']) for c in chapters)} searchable sections."
    )


if __name__ == "__main__":
    main()
