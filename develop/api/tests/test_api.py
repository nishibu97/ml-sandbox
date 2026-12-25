from fastapi.testclient import TestClient

from main import app

client = TestClient(app)


def test_health() -> None:
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_deps() -> None:
    response = client.get("/deps")

    assert response.status_code == 200
    assert response.json() == {
        "depth": 24,
        "width": 8,
        "route_count": 40,
        "leaf_sum": 15390,
        "chain_tip": 15390,
    }


def test_deps_mirror_routes_match_main_route() -> None:
    expected = client.get("/deps").json()

    for index in (0, 39):
        response = client.get(f"/deps/r{index}")
        assert response.status_code == 200
        assert response.json() == expected
