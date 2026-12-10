"""
Tests for restocking API endpoints and the restocking fields on demand forecasts.
"""
import pytest

import main


@pytest.fixture(autouse=True)
def clean_restock_orders():
    """Restock orders live in module-level memory; reset so tests stay independent."""
    main.restock_orders.clear()
    yield
    main.restock_orders.clear()


def _forecast(client, sku):
    forecasts = client.get("/api/demand").json()
    return next(f for f in forecasts if f["item_sku"] == sku)


class TestDemandRestockFields:
    """Test suite for restocking attributes on /api/demand."""

    def test_demand_forecasts_have_restock_fields(self, client):
        """Every forecast carries the cost, stock and lead time data restocking needs."""
        data = client.get("/api/demand").json()
        assert len(data) > 0

        for forecast in data:
            assert isinstance(forecast["unit_cost"], (int, float))
            assert forecast["unit_cost"] > 0
            assert isinstance(forecast["quantity_on_hand"], int)
            assert forecast["quantity_on_hand"] >= 0
            assert isinstance(forecast["lead_time_days"], int)
            assert forecast["lead_time_days"] > 0
            assert forecast["category"]
            assert forecast["warehouse"]


class TestRestockOrderEndpoints:
    """Test suite for submitting and listing restocking orders."""

    def test_get_restock_orders_empty(self, client):
        """No orders exist before any are submitted."""
        response = client.get("/api/restock-orders")
        assert response.status_code == 200
        assert response.json() == []

    def test_create_restock_order(self, client):
        """A valid order is created with server-computed totals and lead time."""
        wdg = _forecast(client, "WDG-001")
        response = client.post("/api/restock-orders", json={
            "budget": 10000,
            "items": [{"sku": "WDG-001", "quantity": 10}],
        })
        assert response.status_code == 201

        order = response.json()
        assert order["status"] == "Submitted"
        assert order["order_number"].startswith("RST-")
        assert order["budget"] == 10000
        assert abs(order["total_cost"] - 10 * wdg["unit_cost"]) < 0.01
        assert order["lead_time_days"] == wdg["lead_time_days"]
        assert "T" in order["submitted_at"]
        assert "T" in order["expected_delivery"]

        line = order["items"][0]
        assert line["sku"] == "WDG-001"
        assert line["quantity"] == 10
        assert abs(line["line_total"] - 10 * wdg["unit_cost"]) < 0.01

    def test_restock_order_lead_time_is_slowest_item(self, client):
        """Order lead time equals the longest lead time among its items."""
        slow = _forecast(client, "MTR-304")
        fast = _forecast(client, "GSK-203")
        assert slow["lead_time_days"] > fast["lead_time_days"]

        response = client.post("/api/restock-orders", json={
            "budget": 100000,
            "items": [
                {"sku": "GSK-203", "quantity": 5},
                {"sku": "MTR-304", "quantity": 1},
            ],
        })
        assert response.status_code == 201
        assert response.json()["lead_time_days"] == slow["lead_time_days"]

    def test_restock_order_ignores_client_prices(self, client):
        """Costs come from server data even if the client sends its own price."""
        wdg = _forecast(client, "WDG-001")
        response = client.post("/api/restock-orders", json={
            "budget": 10000,
            "items": [{"sku": "WDG-001", "quantity": 2, "unit_cost": 0.01}],
        })
        assert response.status_code == 201
        assert abs(response.json()["total_cost"] - 2 * wdg["unit_cost"]) < 0.01

    def test_created_order_appears_in_list_newest_first(self, client):
        """Submitted orders are listed, most recent first."""
        for qty in (1, 2):
            client.post("/api/restock-orders", json={
                "budget": 10000,
                "items": [{"sku": "WDG-001", "quantity": qty}],
            })

        orders = client.get("/api/restock-orders").json()
        assert len(orders) == 2
        assert orders[0]["items"][0]["quantity"] == 2
        assert orders[0]["order_number"] != orders[1]["order_number"]

    def test_restock_order_over_budget(self, client):
        """An order costing more than its budget is rejected."""
        response = client.post("/api/restock-orders", json={
            "budget": 1,
            "items": [{"sku": "WDG-001", "quantity": 10}],
        })
        assert response.status_code == 400
        assert "budget" in response.json()["detail"].lower()
        assert client.get("/api/restock-orders").json() == []

    def test_restock_order_empty_items(self, client):
        """An order with no items is rejected."""
        response = client.post("/api/restock-orders", json={"budget": 1000, "items": []})
        assert response.status_code == 400
        assert "detail" in response.json()

    def test_restock_order_unknown_sku(self, client):
        """An unknown SKU is rejected."""
        response = client.post("/api/restock-orders", json={
            "budget": 1000,
            "items": [{"sku": "NOPE-999", "quantity": 1}],
        })
        assert response.status_code == 400
        assert "unknown sku" in response.json()["detail"].lower()

    @pytest.mark.parametrize("quantity", [0, -5])
    def test_restock_order_non_positive_quantity(self, client, quantity):
        """Zero or negative quantities are rejected."""
        response = client.post("/api/restock-orders", json={
            "budget": 1000,
            "items": [{"sku": "WDG-001", "quantity": quantity}],
        })
        assert response.status_code == 400

    def test_restock_order_missing_fields(self, client):
        """A malformed body fails schema validation."""
        response = client.post("/api/restock-orders", json={"items": []})
        assert response.status_code == 422
