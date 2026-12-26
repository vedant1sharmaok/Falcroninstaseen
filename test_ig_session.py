import time
import ig_session as ig


def test_code_is_requested_before_it_is_accepted():
    ig.reset_state()
    ig.CODE_WAIT = 3
    seen = []

    def runner(username, password, ask):
        seen.append(("started", ig.state["state"], username, password))
        code = ask("Instagram is asking for your 2FA code. Enter the 6-digit code from your authenticator.")
        seen.append(("code", code))
        return "session"

    # A code sent with the password must be ignored.
    ig.submit(username="alice", password="secret", code="111111", on_success=seen.append, perform=runner)
    deadline = time.time() + 2
    while ig.state["state"] != "need_code" and time.time() < deadline:
        time.sleep(0.02)
    assert ig.state["state"] == "need_code", ig.state
    assert "2FA" in ig.state["message"]
    assert ig.send_code("654321") is True
    deadline = time.time() + 2
    while "session" not in seen and time.time() < deadline:
        time.sleep(0.02)
    assert seen[0][0] == "started"
    assert seen[0][1] == "working"
    assert seen[1] == ("code", "654321")
    assert seen[-1] == "session"
    assert ig.state["state"] == "ok"
    ig.reset_state()


def test_code_before_request_does_not_start_login():
    ig.reset_state()
    called = []

    def runner(*_):
        called.append(True)
        return "nope"

    ig.submit(code="123456", perform=runner)
    time.sleep(0.1)
    assert called == []
    assert ig.state["state"] == "idle"
    assert "has not asked" in ig.state["message"]


if __name__ == "__main__":
    test_code_before_request_does_not_start_login()
    test_code_is_requested_before_it_is_accepted()
    print("ok")
