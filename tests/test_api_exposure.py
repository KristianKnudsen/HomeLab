"""Recon-surface checks — what an unauthenticated visitor can learn about
the server without ever logging in.
"""
def test_docs_are_not_publicly_browsable(client):
    for path in ("/docs", "/redoc", "/openapi.json"):
        r = client.get(path)
        assert r.status_code == 404, f"{path} returned {r.status_code}, should be disabled entirely"


def test_404_body_does_not_leak_internals(client):
    r = client.get("/this-route-does-not-exist")
    assert r.status_code == 404
    # A generic body, not a stack trace or file path.
    assert "Traceback" not in r.text
    assert "asuswrt" not in r.text.lower()
