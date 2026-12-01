"""
Tests for restocking API endpoints.
"""
import pytest

import main


@pytest.fixture(autouse=True)
def clear_restock_orders():
    """Submitted orders are module-level state; reset them around each test."""
    main.restock_orders.clear()
    yield
    main.restock_orders.clear()


class TestRestockRecommendations:
    """Test suite for budget-based restocking recommendations."""

    def test_default_budget_is_half_of_max(self, client):
        """Without a budget, the plan uses half the full restock cost."""
        response = client.get("/api/restocking/recommendations")
        assert response.status_code == 200

        data = response.json()
        # Half the max, rounded down to the $50 slider step
        assert data["budget"] % main.BUDGET_STEP == 0
        assert data["max_budget"] / 2 - main.BUDGET_STEP < data["budget"] <= data["max_budget"] / 2
        assert data["total_cost"] <= data["budget"]

    def test_plan_stays_within_budget(self, client):
        """Total cost never exceeds the budget, and the remainder adds up."""
        for budget in [0, 100, 2500, 10000, 50000]:
            data = client.get(f"/api/restocking/recommendations?budget={budget}").json()
            assert data["total_cost"] <= budget
            assert data["remaining_budget"] == pytest.approx(budget - data["total_cost"], abs=0.01)
            line_total = sum(i["line_cost"] for i in data["items"])
            assert data["total_cost"] == pytest.approx(line_total, abs=0.01)

    def test_zero_budget_recommends_nothing(self, client):
        data = client.get("/api/restocking/recommendations?budget=0").json()
        assert data["items"] == []
        assert data["total_cost"] == 0

    def test_full_budget_covers_every_gap(self, client):
        """At the max budget, every item with rising demand is fully restocked."""
        max_budget = client.get("/api/restocking/recommendations").json()["max_budget"]
        data = client.get(f"/api/restocking/recommendations?budget={max_budget}").json()

        assert data["total_cost"] == pytest.approx(max_budget, abs=0.01)
        for item in data["items"]:
            assert item["quantity"] == item["demand_gap"]

    def test_decreasing_demand_is_never_recommended(self, client):
        data = client.get("/api/restocking/recommendations?budget=1000000").json()
        assert all(item["trend"] != "decreasing" for item in data["items"])
        assert all(item["demand_gap"] > 0 for item in data["items"])

    def test_items_ordered_by_demand_gap(self, client):
        data = client.get("/api/restocking/recommendations?budget=1000000").json()
        gaps = [item["demand_gap"] for item in data["items"]]
        assert gaps == sorted(gaps, reverse=True)

    def test_lines_meet_minimum_order_quantity(self, client):
        """Every line is at least the minimum, or the item's whole gap if smaller."""
        for budget in [100, 500, 2000, 4000, 7000]:
            data = client.get(f"/api/restocking/recommendations?budget={budget}").json()
            for item in data["items"]:
                assert item["quantity"] >= min(main.MIN_ORDER_QUANTITY, item["demand_gap"])

    def test_small_leftover_not_spent_on_tiny_lines(self, client):
        """$2,000 covers the oil filters ($1,935). The $65 left can't buy 25 widgets or
        gaskets, so those are skipped; the bearings' whole gap is 2 units ($37.50), so it fits."""
        data = client.get("/api/restocking/recommendations?budget=2000").json()
        assert [i["item_sku"] for i in data["items"]] == ["FLT-405", "BRG-102"]
        assert data["remaining_budget"] == pytest.approx(27.5, abs=0.01)

    @pytest.mark.parametrize("budget", ["nan", "inf", "-inf"])
    def test_non_finite_budget_rejected(self, client, budget):
        response = client.get(f"/api/restocking/recommendations?budget={budget}")
        assert response.status_code == 400

    def test_negative_budget_rejected(self, client):
        response = client.get("/api/restocking/recommendations?budget=-5")
        assert response.status_code == 400


class TestRestockOrders:
    """Test suite for submitting and listing restocking orders."""

    def test_no_orders_initially(self, client):
        response = client.get("/api/restocking/orders")
        assert response.status_code == 200
        assert response.json() == []

    def test_place_order_from_recommendations(self, client):
        """An order built from the plan is priced from server data and listed."""
        plan = client.get("/api/restocking/recommendations?budget=5000").json()
        payload = {"items": [{"item_sku": i["item_sku"], "quantity": i["quantity"]} for i in plan["items"]]}

        response = client.post("/api/restocking/orders", json=payload)
        assert response.status_code == 201

        order = response.json()
        assert order["status"] == "Submitted"
        assert order["order_number"].startswith("RST-")
        assert order["total_cost"] == pytest.approx(plan["total_cost"], abs=0.01)
        assert order["lead_time_days"] == max(i["lead_time_days"] for i in plan["items"])

        listed = client.get("/api/restocking/orders").json()
        assert [o["id"] for o in listed] == [order["id"]]

    def test_expected_delivery_uses_longest_lead_time(self, client):
        from datetime import datetime

        payload = {"items": [{"item_sku": "GSK-203", "quantity": 10}, {"item_sku": "WDG-001", "quantity": 5}]}
        order = client.post("/api/restocking/orders", json=payload).json()

        submitted = datetime.fromisoformat(order["submitted_at"])
        expected = datetime.fromisoformat(order["expected_delivery"])
        assert (expected - submitted).days == order["lead_time_days"] == 10

    def test_orders_listed_newest_first(self, client):
        first = client.post("/api/restocking/orders", json={"items": [{"item_sku": "GSK-203", "quantity": 1}]}).json()
        second = client.post("/api/restocking/orders", json={"items": [{"item_sku": "FLT-405", "quantity": 1}]}).json()
        listed = client.get("/api/restocking/orders").json()
        assert [o["id"] for o in listed] == [second["id"], first["id"]]

    @pytest.mark.parametrize("payload", [
        {"items": []},
        {"items": [{"item_sku": "NOPE-000", "quantity": 1}]},
        {"items": [{"item_sku": "GSK-203", "quantity": 0}]},
    ])
    def test_invalid_orders_rejected(self, client, payload):
        response = client.post("/api/restocking/orders", json=payload)
        assert response.status_code == 400


class TestOpenOrdersReduceRecommendations:
    """Submitted orders count against each item's demand gap."""

    def _gap(self, client, sku):
        items = client.get("/api/restocking/recommendations?budget=1000000").json()["items"]
        return next((i for i in items if i["item_sku"] == sku), None)

    def test_order_reduces_gap(self, client):
        before = self._gap(client, "WDG-001")
        assert before["on_order"] == 0

        client.post("/api/restocking/orders", json={"items": [{"item_sku": "WDG-001", "quantity": 60}]})

        after = self._gap(client, "WDG-001")
        assert after["on_order"] == 60
        assert after["demand_gap"] == before["demand_gap"] - 60

    def test_fully_ordered_item_drops_out(self, client):
        gap = self._gap(client, "GSK-203")["demand_gap"]
        client.post("/api/restocking/orders", json={"items": [{"item_sku": "GSK-203", "quantity": gap}]})
        assert self._gap(client, "GSK-203") is None

    def test_max_budget_shrinks_after_order(self, client):
        before = client.get("/api/restocking/recommendations").json()["max_budget"]
        client.post("/api/restocking/orders", json={"items": [{"item_sku": "FLT-405", "quantity": 100}]})
        after = client.get("/api/restocking/recommendations").json()["max_budget"]
        assert after == pytest.approx(before - 100 * 12.90, abs=0.01)

    def test_placing_the_same_plan_twice_does_not_double_order(self, client):
        plan = client.get("/api/restocking/recommendations?budget=1000000").json()
        client.post("/api/restocking/orders", json={"items": [{"item_sku": i["item_sku"], "quantity": i["quantity"]} for i in plan["items"]]})
        again = client.get("/api/restocking/recommendations?budget=1000000").json()
        assert again["items"] == []


class TestOrderValidation:
    """The order endpoint enforces the remaining need on its own, not just the UI."""

    def test_second_post_of_same_plan_is_rejected(self, client):
        plan = client.get("/api/restocking/recommendations?budget=1000000").json()
        payload = {"items": [{"item_sku": i["item_sku"], "quantity": i["quantity"]} for i in plan["items"]]}
        assert client.post("/api/restocking/orders", json=payload).status_code == 201
        assert client.post("/api/restocking/orders", json=payload).status_code == 409
        assert len(client.get("/api/restocking/orders").json()) == 1

    def test_over_ordering_rejected(self, client):
        response = client.post("/api/restocking/orders", json={"items": [{"item_sku": "GSK-203", "quantity": 101}]})
        assert response.status_code == 409

    def test_falling_demand_sku_rejected(self, client):
        response = client.post("/api/restocking/orders", json={"items": [{"item_sku": "MTR-304", "quantity": 1}]})
        assert response.status_code == 409

    def test_duplicate_sku_in_one_order_rejected(self, client):
        payload = {"items": [{"item_sku": "GSK-203", "quantity": 5}, {"item_sku": "GSK-203", "quantity": 5}]}
        assert client.post("/api/restocking/orders", json=payload).status_code == 400

    def test_rejected_order_saves_nothing(self, client):
        payload = {"items": [{"item_sku": "GSK-203", "quantity": 5}, {"item_sku": "WDG-001", "quantity": 9999}]}
        assert client.post("/api/restocking/orders", json=payload).status_code == 409
        assert client.get("/api/restocking/orders").json() == []

    def test_small_gap_item_recommended_in_full(self, client):
        """BRG-102 needs only 2 units, below the 25-unit minimum, so the whole gap is allowed."""
        items = client.get("/api/restocking/recommendations?budget=1000000").json()["items"]
        bearing = next(i for i in items if i["item_sku"] == "BRG-102")
        assert bearing["demand_gap"] < main.MIN_ORDER_QUANTITY
        assert bearing["quantity"] == bearing["demand_gap"]

    def test_concurrent_orders_get_unique_numbers(self, client):
        from concurrent.futures import ThreadPoolExecutor

        def place(_):
            return client.post("/api/restocking/orders", json={"items": [{"item_sku": "FLT-405", "quantity": 1}]})

        with ThreadPoolExecutor(max_workers=8) as pool:
            responses = list(pool.map(place, range(20)))
        assert all(r.status_code == 201 for r in responses)
        numbers = [r.json()["order_number"] for r in responses]
        assert len(numbers) == len(set(numbers))
