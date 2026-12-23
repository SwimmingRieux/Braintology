from html import escape
from html.parser import HTMLParser


class DiaryMarkup(HTMLParser):
    """Keep the diary's supported formatting and derive its searchable prose."""

    blocks = {"div", "p", "ol", "ul", "li"}
    tags = blocks | {"b", "strong", "i", "em", "u", "s", "strike", "code", "br"}
    ignored = {"script", "style", "template"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.words = []
        self.open_tags = []
        self.ignored_tag = None

    def handle_starttag(self, tag, attributes):
        if self.ignored_tag:
            return
        if tag in self.ignored:
            self.ignored_tag = tag
            return
        if tag not in self.tags:
            return
        self.parts.append(f"<{tag}>")
        if tag == "br":
            self.words.append("\n")
        else:
            if tag in self.blocks:
                self._separate_blocks()
            self.open_tags.append(tag)

    def handle_endtag(self, tag):
        if self.ignored_tag:
            if self.ignored_tag == tag:
                self.ignored_tag = None
            return
        if tag in self.open_tags:
            while self.open_tags:
                opened = self.open_tags.pop()
                self.parts.append(f"</{opened}>")
                if opened in self.blocks:
                    self._separate_blocks()
                if opened == tag:
                    break

    def handle_data(self, text):
        if self.ignored_tag is None:
            self.parts.append(escape(text, quote=False))
            self.words.append(text)

    def _separate_blocks(self):
        if self.words and not self.words[-1].endswith("\n"):
            self.words.append("\n")

    def result(self):
        while self.open_tags:
            self.parts.append(f"</{self.open_tags.pop()}>")
        return "".join(self.parts), "".join(self.words).strip()


def clean_markup(html):
    parser = DiaryMarkup()
    parser.feed(html)
    parser.close()
    return parser.result()
