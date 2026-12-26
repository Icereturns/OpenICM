from openicm.auth import AuthManager


def test_auth_manager_roles_and_guardrails(tmp_path):
    auth = AuthManager(tmp_path / "auth_test.db")
    # Open access before any user is created
    assert auth.is_enabled() is False

    # First user MUST be an admin
    try:
        auth.create_user("tablet", "1234", "viewer")
        assert False, "Expected ValueError when first user is not admin"
    except ValueError:
        pass

    admin = auth.create_user("admin", "secret123", "admin")
    assert auth.is_enabled() is True
    assert admin["role"] == "admin"

    regular = auth.create_user("family", "pass1234", "user")
    viewer = auth.create_user("tablet", "view1234", "viewer")
    assert regular["role"] == "user"
    assert viewer["role"] == "viewer"

    # Cannot delete or demote the last remaining admin while other users exist
    try:
        auth.delete_user(admin["id"])
        assert False, "Should not delete last admin"
    except ValueError:
        pass
    try:
        auth.update_user(admin["id"], role="user")
        assert False, "Should not demote last admin"
    except ValueError:
        pass

    # Authentication & session roundtrip
    assert auth.authenticate("tablet", "wrong") is None
    sess = auth.authenticate("tablet", "view1234", remember=True)
    assert sess is not None
    assert sess["role"] == "viewer"
    loaded = auth.get_session(sess["token"])
    assert loaded is not None
    assert loaded["username"] == "tablet"

    # Logout revokes session
    auth.revoke_session(sess["token"])
    assert auth.get_session(sess["token"]) is None
