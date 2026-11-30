from paper_review.paper import _page_text


class _Page:
    def __init__(self, fragments: list[tuple[str, str]]) -> None:
        self.fragments = fragments

    def extract_text(self, visitor_text=None) -> str:
        for text, font in self.fragments:
            visitor_text(text, None, None, {"/BaseFont": font}, 10)
        return "".join(text for text, _ in self.fragments)


def test_math_italic_greek_is_decoded_only_in_math_fonts() -> None:
    page = _Page([
        ("Let ", "/ABCDEF+Times-Roman"),
        ("'\x1e\x15\x03", "/GBRZDG+MT2MIT"),
        (" in ", "/ABCDEF+Times-Roman"),
        ("\x0f \x18\n", "/XYZ+CMMI10"),
        ("it's", "/ABCDEF+Times-Roman"),
    ])

    assert _page_text(page) == "Let φϕλΛ in ϵ ξ\nit's"
