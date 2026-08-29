"""End-to-end version of the scoping guarantee in test_storage_scoping.py —
this drives it through the real HTTP route (auth, resolve_scope, and the
filebrowser call all wired together), with a fake filebrowser backend
(conftest.py's mocked_filebrowser/FAKE_FS) so it doesn't need a live
instance to run.
"""
def test_member_only_sees_their_own_files(client, alice_cookies, mocked_filebrowser):
    r = client.get("/storage/list", params={"path": "/"}, headers=alice_cookies)
    assert r.status_code == 200
    names = [item["name"] for item in r.json()["items"]]
    assert names == ["alice-secret.txt"]


def test_member_cannot_list_another_members_folder_via_traversal(client, alice_cookies, mocked_filebrowser):
    r = client.get("/storage/list", params={"path": "/../bob"}, headers=alice_cookies)
    # resolve_scope confines this to /users/alice/bob (nonexistent), never
    # /users/bob — the fake backend 404s, and bob's data is never touched.
    assert r.status_code == 404
    assert "bob-secret" not in r.text


def test_admin_can_browse_into_a_members_real_folder(client, admin_cookies, mocked_filebrowser):
    r = client.get("/storage/list", params={"path": "/users/bob"}, headers=admin_cookies)
    assert r.status_code == 200
    names = [item["name"] for item in r.json()["items"]]
    assert names == ["bob-secret.txt"]
