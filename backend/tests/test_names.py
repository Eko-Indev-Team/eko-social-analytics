from app.core.names import name_from_email


def test_name_from_email_reads_like_a_name() -> None:
    assert name_from_email("asha.verma@example.com") == "Asha Verma"
    assert name_from_email("ravi_kumar-singh@example.com") == "Ravi Kumar Singh"
    assert name_from_email("neha@example.com") == "Neha"
    assert name_from_email("") == ""
