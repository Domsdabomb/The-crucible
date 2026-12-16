from app.admin.routes import ALLOWED_TRANSITIONS, VALID_STATUSES, _calc_tax


def test_calc_tax_matches_documented_bc_rates():
    # GST 5%, PST 7% of (labour + parts) — see CLAUDE.md "Key Business Logic"
    gst, pst = _calc_tax(labour_cents=10050, parts_cents=5000)
    taxable = 10050 + 5000
    assert gst == round(taxable * 0.05)
    assert pst == round(taxable * 0.07)


def test_calc_tax_zero_amounts():
    assert _calc_tax(0, 0) == (0, 0)


def test_every_status_has_a_transitions_entry():
    assert set(ALLOWED_TRANSITIONS.keys()) == set(VALID_STATUSES)


def test_closed_is_a_terminal_state():
    assert ALLOWED_TRANSITIONS["closed"] == set()


def test_every_transition_target_is_a_valid_status():
    for status, targets in ALLOWED_TRANSITIONS.items():
        for target in targets:
            assert target in VALID_STATUSES, f"{status!r} -> {target!r} is not a real status"


def test_illegal_status_transition_returns_422(admin_client, csrf_extractor):
    resp = admin_client.get("/admin/jobs/new")
    token = csrf_extractor(resp.get_data(as_text=True))
    resp = admin_client.post("/admin/jobs/new", data={
        "customer_name": "Jane Doe",
        "customer_phone": "+12505550123",
        "device_make": "Apple",
        "device_model": "iPhone 15",
        "priority": "normal",
        "quoted_cents": "0",
        "csrf_token": token,
    })
    job_id = int(resp.headers["Location"].rstrip("/").rsplit("/", 1)[-1])

    resp = admin_client.get(f"/admin/jobs/{job_id}")
    token = csrf_extractor(resp.get_data(as_text=True))
    # a fresh job is 'received'; 'received' -> 'picked_up' is not an allowed jump
    resp = admin_client.post(f"/admin/jobs/{job_id}/status", data={
        "status": "picked_up", "changed_by": "tester", "csrf_token": token,
    })
    assert resp.status_code == 422


def test_legal_status_transition_succeeds(admin_client, csrf_extractor):
    resp = admin_client.get("/admin/jobs/new")
    token = csrf_extractor(resp.get_data(as_text=True))
    resp = admin_client.post("/admin/jobs/new", data={
        "customer_name": "Jane Doe",
        "customer_phone": "+12505550124",
        "device_make": "Apple",
        "device_model": "iPhone 15",
        "priority": "normal",
        "quoted_cents": "0",
        "csrf_token": token,
    })
    job_id = int(resp.headers["Location"].rstrip("/").rsplit("/", 1)[-1])

    resp = admin_client.get(f"/admin/jobs/{job_id}")
    token = csrf_extractor(resp.get_data(as_text=True))
    resp = admin_client.post(f"/admin/jobs/{job_id}/status", data={
        "status": "diagnosed", "changed_by": "tester", "csrf_token": token,
    }, follow_redirects=True)
    assert resp.status_code == 200
    assert b"badge-diagnosed" in resp.data


def _make_job_at_status(db, status, phone):
    cust_id = db.execute(
        "INSERT INTO customers (name, phone) VALUES (?, ?)",
        ("Side Effect Cust", phone),
    ).lastrowid
    dev_id = db.execute(
        "INSERT INTO devices (customer_id, make, model) VALUES (?, ?, ?)",
        (cust_id, "Apple", "iPhone 15"),
    ).lastrowid
    job_id = db.execute(
        "INSERT INTO repair_jobs (device_id, customer_id, status) VALUES (?, ?, ?)",
        (dev_id, cust_id, status),
    ).lastrowid
    db.execute(
        "INSERT INTO job_status_history (job_id, old_status, new_status, changed_by) "
        "VALUES (?, NULL, ?, 'test')",
        (job_id, status),
    )
    db.commit()
    return job_id


def _post_status(admin_client, csrf_extractor, job_id, status):
    resp = admin_client.get(f"/admin/jobs/{job_id}")
    token = csrf_extractor(resp.get_data(as_text=True))
    return admin_client.post(f"/admin/jobs/{job_id}/status", data={
        "status": status, "changed_by": "tester", "csrf_token": token,
    }, follow_redirects=True)


def test_job_new_sms_failure_still_saves(
    admin_client, db, csrf_extractor, monkeypatch
):
    def fail_sms(*_args, **_kwargs):
        raise RuntimeError("SMS provider crashed")

    monkeypatch.setattr("app.admin.routes.sms_intake", fail_sms)
    resp = admin_client.get("/admin/jobs/new")
    token = csrf_extractor(resp.get_data(as_text=True))
    resp = admin_client.post("/admin/jobs/new", data={
        "customer_name": "Jane Doe",
        "customer_phone": "+12505550501",
        "device_make": "Apple",
        "device_model": "iPhone 15",
        "priority": "normal",
        "quoted_cents": "0",
        "csrf_token": token,
    }, headers={"Accept": "application/json"})
    assert resp.status_code == 201
    body = resp.get_json()
    assert body["success"] is True
    assert body["sms"]["success"] is False
    assert "SMS provider crashed" in body["sms"]["error_message"]
    row = db.execute(
        "SELECT status FROM repair_jobs WHERE id = ?", (body["job_id"],)
    ).fetchone()
    assert row["status"] == "received"


def test_job_update_ready_sms_failure_still_saves(
    admin_client, db, csrf_extractor, monkeypatch
):
    job_id = _make_job_at_status(db, "quality_check", "+12505550502")

    def fail_sms(*_args, **_kwargs):
        raise RuntimeError("SMS provider crashed")

    monkeypatch.setattr("app.admin.routes.sms_ready", fail_sms)
    resp = _post_status(admin_client, csrf_extractor, job_id, "ready")
    assert resp.status_code == 200
    row = db.execute(
        "SELECT status FROM repair_jobs WHERE id = ?", (job_id,)
    ).fetchone()
    assert row["status"] == "ready"


def test_job_update_pickup_reward_failure_still_saves(
    admin_client, db, csrf_extractor, monkeypatch
):
    job_id = _make_job_at_status(db, "ready", "+12505550503")

    def fail_reward(*_args, **_kwargs):
        raise RuntimeError("wallet crashed")

    monkeypatch.setattr("app.admin.routes.reward_job_pickup", fail_reward)
    resp = _post_status(admin_client, csrf_extractor, job_id, "picked_up")
    assert resp.status_code == 200
    row = db.execute(
        "SELECT status FROM repair_jobs WHERE id = ?", (job_id,)
    ).fetchone()
    assert row["status"] == "picked_up"
