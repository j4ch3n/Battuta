"""C5: no code path in marketing-service selects or returns an email. The package source is searched as text, so a query or
result field that names an email fails here. The count query's text is checked in test_sign_up_total."""

import re
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[2] / "src" / "battuta_marketing"


def test_no_source_file_names_an_email():
    offenders = sorted(
        str(path.relative_to(SOURCE))
        for path in SOURCE.rglob("*.py")
        if re.search("email", path.read_text(encoding="utf-8"), re.IGNORECASE)
    )

    assert offenders == []
