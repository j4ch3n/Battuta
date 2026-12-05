"""Splice a block before a page's real closing body tag, leaving every other byte of the page untouched."""

from html.parser import HTMLParser


class _BodyEnd(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.position = None  # (line, column) of the last </body> tag

    def handle_endtag(self, tag):
        if tag == "body":
            self.position = self.getpos()


def insert_before_body_end(html: str, block: str) -> str | None:
    parser = _BodyEnd()
    parser.feed(html)
    parser.close()
    if parser.position is None:
        return None
    line, column = parser.position
    # HTMLParser counts lines by "\n" only, so split on that alone.
    lines = html.split("\n")
    offset = sum(len(text) + 1 for text in lines[:line - 1]) + column
    return html[:offset] + block + "\n" + html[offset:]
