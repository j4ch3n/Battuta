import pytest

from battuta_artifacts.html_insert import insert_before_body_end


@pytest.mark.parametrize("html, expected", [
    ("<html><body><p>x</p></body></html>", "<html><body><p>x</p>B\n</body></html>"),
    ("<body><script>const s = '</body>';</script></body>", "<body><script>const s = '</body>';</script>B\n</body>"),
    ("<body><!-- </body> --></BODY>", "<body><!-- </body> -->B\n</BODY>"),
    ("<html>\n<body>\n<p>x</p>\n</body>\n</html>", "<html>\n<body>\n<p>x</p>\nB\n</body>\n</html>"),
    ("<p>no body</p>", None),
])
def test_insert_before_body_end(html, expected):
    assert insert_before_body_end(html, "B") == expected
