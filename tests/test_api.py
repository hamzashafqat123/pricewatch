PRODUCT_URL = "https://shop.example/products/kettle"


def create(client, url=PRODUCT_URL, target=80):
    response = client.post("/api/products", json={"url": url, "target_price": target})
    assert response.status_code == 201, response.text
    return response.json()


def test_health(client):
    body = client.get("/api/health").json()
    assert body["status"] == "ok" and body["database"] == "ok"
    assert body["scheduler_enabled"] is False


def test_product_crud(client):
    product = create(client)
    assert product["target_price"] == 80.0 and product["current_price"] is None and product["active"]

    assert client.get(f"/api/products/{product['id']}").json()["url"] == PRODUCT_URL
    assert len(client.get("/api/products").json()) == 1

    patched = client.patch(f"/api/products/{product['id']}", json={"target_price": "72.50", "active": False})
    assert patched.status_code == 200
    assert patched.json()["target_price"] == 72.5 and patched.json()["active"] is False
    assert client.get("/api/products?active=true").json() == []

    assert client.delete(f"/api/products/{product['id']}").status_code == 204
    assert client.get(f"/api/products/{product['id']}").status_code == 404


def test_errors_are_problem_json(client):
    missing = client.get("/api/products/999")
    assert missing.status_code == 404
    assert missing.headers["content-type"] == "application/problem+json"
    assert missing.json()["title"] == "Not found" and missing.json()["status"] == 404

    invalid = client.post("/api/products", json={"url": "not-a-url", "target_price": -5})
    assert invalid.status_code == 422
    assert invalid.headers["content-type"] == "application/problem+json"
    fields = {e["loc"][-1] for e in invalid.json()["errors"]}
    assert fields == {"url", "target_price"}

    create(client)
    duplicate = client.post("/api/products", json={"url": PRODUCT_URL, "target_price": 10})
    assert duplicate.status_code == 409

    assert client.get("/api/nope").headers["content-type"] == "application/problem+json"


def test_manual_check_history_and_alerts(client, web, spy, jsonld_page):
    product = create(client, target=80)
    pid = product["id"]

    web.page(PRODUCT_URL, jsonld_page("99.00"))
    first = client.post(f"/api/products/{pid}/check").json()
    assert first == {
        "product_id": pid,
        "status": "ok",
        "price": 99.0,
        "currency": "USD",
        "error": None,
        "alerts_created": 0,
    }

    web.page(PRODUCT_URL, jsonld_page("79.00"))
    second = client.post(f"/api/products/{pid}/check").json()
    assert second["alerts_created"] == 2

    history = client.get(f"/api/products/{pid}/history?days=7").json()
    assert [p["price"] for p in history["points"]] == [99.0, 79.0]
    assert history["points"][0]["checked_at"].endswith("Z") or "+00:00" in history["points"][0]["checked_at"]

    alerts = client.get(f"/api/alerts?product_id={pid}").json()
    assert {a["kind"] for a in alerts} == {"target_reached", "price_drop"}
    drop = next(a for a in alerts if a["kind"] == "price_drop")
    assert drop["drop_percent"] == 20.2 and drop["delivered"] is True
    assert len(spy.sent) == 2

    product = client.get(f"/api/products/{pid}").json()
    assert product["current_price"] == 79.0 and product["name"] == "Test Kettle"


def test_check_reports_blocked_and_failed(client, web):
    web.robots["https://strict.example"] = (200, "User-agent: *\nDisallow: /\n")
    blocked = create(client, url="https://strict.example/item")
    broken = create(client, url="https://shop.example/missing")

    assert client.post(f"/api/products/{blocked['id']}/check").json()["status"] == "blocked"
    result = client.post(f"/api/products/{broken['id']}/check").json()
    assert result["status"] == "failed" and result["error"] == "HTTP 404"
    assert client.get(f"/api/products/{broken['id']}").json()["last_error"] == "HTTP 404"


def test_run_all_checks(client, web, jsonld_page):
    web.page(PRODUCT_URL, jsonld_page("50"))
    create(client)
    create(client, url="https://shop.example/missing")
    body = client.post("/api/checks/run").json()
    assert (body["checked"], body["ok"], body["failed"], body["alerts_created"]) == (2, 1, 1, 1)


def test_check_unknown_product_404(client):
    assert client.post("/api/products/42/check").status_code == 404


def test_docs_and_demo_page(client):
    assert client.get("/docs").status_code == 200
    schema = client.get("/openapi.json").json()
    assert "/api/products/{product_id}/check" in schema["paths"]
    page = client.get("/")
    assert page.status_code == 200 and "PriceWatch" in page.text
