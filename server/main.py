from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from typing import List, Optional
from datetime import datetime, timedelta
import math
import threading
from pydantic import BaseModel
from mock_data import inventory_items, orders, demand_forecasts, backlog_items, spending_summary, monthly_spending, category_spending, recent_transactions, purchase_orders

app = FastAPI(title="Factory Inventory Management System")

# Quarter mapping for date filtering
QUARTER_MAP = {
    'Q1-2025': ['2025-01', '2025-02', '2025-03'],
    'Q2-2025': ['2025-04', '2025-05', '2025-06'],
    'Q3-2025': ['2025-07', '2025-08', '2025-09'],
    'Q4-2025': ['2025-10', '2025-11', '2025-12']
}

def filter_by_month(items: list, month: Optional[str]) -> list:
    """Filter items by month/quarter based on order_date field"""
    if not month or month == 'all':
        return items

    if month.startswith('Q'):
        # Handle quarters
        if month in QUARTER_MAP:
            months = QUARTER_MAP[month]
            return [item for item in items if any(m in item.get('order_date', '') for m in months)]
    else:
        # Direct month match
        return [item for item in items if month in item.get('order_date', '')]

    return items

def apply_filters(items: list, warehouse: Optional[str] = None, category: Optional[str] = None,
                 status: Optional[str] = None) -> list:
    """Apply common filters to a list of items"""
    filtered = items

    if warehouse and warehouse != 'all':
        filtered = [item for item in filtered if item.get('warehouse') == warehouse]

    if category and category != 'all':
        filtered = [item for item in filtered if item.get('category', '').lower() == category.lower()]

    if status and status != 'all':
        filtered = [item for item in filtered if item.get('status', '').lower() == status.lower()]

    return filtered

# CORS middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Data models
class InventoryItem(BaseModel):
    id: str
    sku: str
    name: str
    category: str
    warehouse: str
    quantity_on_hand: int
    reorder_point: int
    unit_cost: float
    location: str
    last_updated: str

class Order(BaseModel):
    id: str
    order_number: str
    customer: str
    items: List[dict]
    status: str
    order_date: str
    expected_delivery: str
    total_value: float
    actual_delivery: Optional[str] = None
    warehouse: Optional[str] = None
    category: Optional[str] = None

class DemandForecast(BaseModel):
    id: str
    item_sku: str
    item_name: str
    current_demand: int
    forecasted_demand: int
    trend: str
    period: str
    unit_cost: float
    lead_time_days: int

class BacklogItem(BaseModel):
    id: str
    order_id: str
    item_sku: str
    item_name: str
    quantity_needed: int
    quantity_available: int
    days_delayed: int
    priority: str
    has_purchase_order: Optional[bool] = False

class PurchaseOrder(BaseModel):
    id: str
    backlog_item_id: str
    supplier_name: str
    quantity: int
    unit_cost: float
    expected_delivery_date: str
    status: str
    created_date: str
    notes: Optional[str] = None

class CreatePurchaseOrderRequest(BaseModel):
    backlog_item_id: str
    supplier_name: str
    quantity: int
    unit_cost: float
    expected_delivery_date: str
    notes: Optional[str] = None

# API endpoints
@app.get("/")
def root():
    return {"message": "Factory Inventory Management System API", "version": "1.0.0"}

@app.get("/api/inventory", response_model=List[InventoryItem])
def get_inventory(
    warehouse: Optional[str] = None,
    category: Optional[str] = None
):
    """Get all inventory items with optional filtering"""
    return apply_filters(inventory_items, warehouse, category)

@app.get("/api/inventory/{item_id}", response_model=InventoryItem)
def get_inventory_item(item_id: str):
    """Get a specific inventory item"""
    item = next((item for item in inventory_items if item["id"] == item_id), None)
    if not item:
        raise HTTPException(status_code=404, detail="Item not found")
    return item

@app.get("/api/orders", response_model=List[Order])
def get_orders(
    warehouse: Optional[str] = None,
    category: Optional[str] = None,
    status: Optional[str] = None,
    month: Optional[str] = None
):
    """Get all orders with optional filtering"""
    filtered_orders = apply_filters(orders, warehouse, category, status)
    filtered_orders = filter_by_month(filtered_orders, month)
    return filtered_orders

@app.get("/api/orders/{order_id}", response_model=Order)
def get_order(order_id: str):
    """Get a specific order"""
    order = next((order for order in orders if order["id"] == order_id), None)
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    return order

@app.get("/api/demand", response_model=List[DemandForecast])
def get_demand_forecasts():
    """Get demand forecasts"""
    return demand_forecasts

@app.get("/api/backlog", response_model=List[BacklogItem])
def get_backlog():
    """Get backlog items with purchase order status"""
    # Add has_purchase_order flag to each backlog item
    result = []
    for item in backlog_items:
        item_dict = dict(item)
        # Check if this backlog item has a purchase order
        has_po = any(po["backlog_item_id"] == item["id"] for po in purchase_orders)
        item_dict["has_purchase_order"] = has_po
        result.append(item_dict)
    return result

@app.get("/api/dashboard/summary")
def get_dashboard_summary(
    warehouse: Optional[str] = None,
    category: Optional[str] = None,
    status: Optional[str] = None,
    month: Optional[str] = None
):
    """Get summary statistics for dashboard with optional filtering"""
    # Filter inventory
    filtered_inventory = apply_filters(inventory_items, warehouse, category)

    # Filter orders
    filtered_orders = apply_filters(orders, warehouse, category, status)
    filtered_orders = filter_by_month(filtered_orders, month)

    total_inventory_value = sum(item["quantity_on_hand"] * item["unit_cost"] for item in filtered_inventory)
    low_stock_items = len([item for item in filtered_inventory if item["quantity_on_hand"] <= item["reorder_point"]])
    pending_orders = len([order for order in filtered_orders if order["status"] in ["Processing", "Backordered"]])
    total_backlog_items = len(backlog_items)

    return {
        "total_inventory_value": round(total_inventory_value, 2),
        "low_stock_items": low_stock_items,
        "pending_orders": pending_orders,
        "total_backlog_items": total_backlog_items,
        "total_orders_value": sum(order["total_value"] for order in filtered_orders)
    }

@app.get("/api/spending/summary")
def get_spending_summary():
    """Get spending summary statistics"""
    return spending_summary

@app.get("/api/spending/monthly")
def get_monthly_spending():
    """Get monthly spending breakdown"""
    return monthly_spending

@app.get("/api/spending/categories")
def get_category_spending():
    """Get spending by category"""
    return category_spending

@app.get("/api/spending/transactions")
def get_recent_transactions():
    """Get recent transactions"""
    return recent_transactions

@app.get("/api/reports/quarterly")
def get_quarterly_reports():
    """Get quarterly performance reports"""
    # Calculate quarterly statistics from orders
    quarters = {}

    for order in orders:
        order_date = order.get('order_date', '')
        # Determine quarter
        if '2025-01' in order_date or '2025-02' in order_date or '2025-03' in order_date:
            quarter = 'Q1-2025'
        elif '2025-04' in order_date or '2025-05' in order_date or '2025-06' in order_date:
            quarter = 'Q2-2025'
        elif '2025-07' in order_date or '2025-08' in order_date or '2025-09' in order_date:
            quarter = 'Q3-2025'
        elif '2025-10' in order_date or '2025-11' in order_date or '2025-12' in order_date:
            quarter = 'Q4-2025'
        else:
            continue

        if quarter not in quarters:
            quarters[quarter] = {
                'quarter': quarter,
                'total_orders': 0,
                'total_revenue': 0,
                'delivered_orders': 0,
                'avg_order_value': 0
            }

        quarters[quarter]['total_orders'] += 1
        quarters[quarter]['total_revenue'] += order.get('total_value', 0)
        if order.get('status') == 'Delivered':
            quarters[quarter]['delivered_orders'] += 1

    # Calculate averages and fulfillment rate
    result = []
    for q, data in quarters.items():
        if data['total_orders'] > 0:
            data['avg_order_value'] = round(data['total_revenue'] / data['total_orders'], 2)
            data['fulfillment_rate'] = round((data['delivered_orders'] / data['total_orders']) * 100, 1)
        result.append(data)

    # Sort by quarter
    result.sort(key=lambda x: x['quarter'])
    return result

@app.get("/api/reports/monthly-trends")
def get_monthly_trends():
    """Get month-over-month trends"""
    months = {}

    for order in orders:
        order_date = order.get('order_date', '')
        if not order_date:
            continue

        # Extract month (format: YYYY-MM-DD)
        month = order_date[:7]  # Gets YYYY-MM

        if month not in months:
            months[month] = {
                'month': month,
                'order_count': 0,
                'revenue': 0,
                'delivered_count': 0
            }

        months[month]['order_count'] += 1
        months[month]['revenue'] += order.get('total_value', 0)
        if order.get('status') == 'Delivered':
            months[month]['delivered_count'] += 1

    # Convert to list and sort
    result = list(months.values())
    result.sort(key=lambda x: x['month'])
    return result

# ---------------------------------------------------------------------------
# Restocking
# ---------------------------------------------------------------------------

class RestockRecommendation(BaseModel):
    item_sku: str
    item_name: str
    trend: str
    on_order: int
    demand_gap: int
    quantity: int
    unit_cost: float
    line_cost: float
    lead_time_days: int

class RestockPlan(BaseModel):
    budget: float
    max_budget: float
    total_cost: float
    remaining_budget: float
    items: List[RestockRecommendation]

class RestockOrderItem(BaseModel):
    item_sku: str
    quantity: int

class CreateRestockOrderRequest(BaseModel):
    items: List[RestockOrderItem]

class RestockOrderLine(BaseModel):
    item_sku: str
    item_name: str
    quantity: int
    unit_cost: float
    line_cost: float
    lead_time_days: int

class RestockOrder(BaseModel):
    id: str
    order_number: str
    items: List[RestockOrderLine]
    total_cost: float
    status: str
    submitted_at: str
    lead_time_days: int
    expected_delivery: str

# Smallest line worth putting on a purchase order. Below this, leftover budget
# stays unspent rather than buying a handful of units.
MIN_ORDER_QUANTITY = 25

# Matches the Restocking tab's slider step.
BUDGET_STEP = 50

# Submitted restocking orders live in memory, like the rest of the app's data,
# so they are cleared when the server restarts.
restock_orders: List[dict] = []

# FastAPI runs sync handlers in a threadpool. The lock makes "check remaining
# need, number the order, append it" one step, so two simultaneous orders can't
# both pass the check or get the same order number.
restock_orders_lock = threading.Lock()

def _on_order(sku: str) -> int:
    """Units already on submitted restocking orders for this SKU.

    Every submitted order counts as open: nothing marks them delivered yet.
    """
    return sum(
        line["quantity"]
        for order in restock_orders if order["status"] == "Submitted"
        for line in order["items"] if line["item_sku"] == sku
    )

def _demand_gap(forecast: dict) -> int:
    """Units still needed to cover forecast growth, net of units already on order.

    Flat or falling demand needs nothing, and the gap never goes below zero.
    """
    growth = forecast["forecasted_demand"] - forecast["current_demand"]
    return max(growth - _on_order(forecast["item_sku"]), 0)

def _restock_candidates() -> list:
    """Forecast items worth restocking, biggest demand increase first.

    Ties break on SKU so the ordering, and therefore the plan, is deterministic.
    """
    candidates = [f for f in demand_forecasts if _demand_gap(f) > 0]
    return sorted(candidates, key=lambda f: (-_demand_gap(f), f["item_sku"]))

def _max_restock_budget() -> float:
    return round(sum(_demand_gap(f) * f["unit_cost"] for f in demand_forecasts), 2)

@app.get("/api/restocking/recommendations", response_model=RestockPlan)
def get_restock_recommendations(budget: Optional[float] = None):
    """Recommend what to restock within a budget.

    Greedy fill: walk items from biggest demand increase to smallest and buy as
    many of each as the remaining budget allows, up to that item's demand gap.
    A partial quantity is allowed, but only if it reaches MIN_ORDER_QUANTITY
    (or the whole gap, when the gap itself is smaller). Otherwise the item is
    skipped and the budget flows to the next one.
    With no budget given, the default is half the cost of restocking everything.
    """
    if budget is not None and (not math.isfinite(budget) or budget < 0):
        raise HTTPException(status_code=400, detail="Budget must be a non-negative number")

    # Read open orders under the same lock that guards writes, so a plan never
    # sees an order half-way through being placed.
    with restock_orders_lock:
        max_budget = _max_restock_budget()
        if budget is None:
            # Half the max, rounded down to the slider's $50 step so the
            # default lines up with a position the slider can show.
            budget = float(math.floor(max_budget / 2 / BUDGET_STEP) * BUDGET_STEP)

        remaining = budget
        items = []
        for f in _restock_candidates():
            gap = _demand_gap(f)
            affordable = int(remaining // f["unit_cost"])
            quantity = min(gap, affordable)
            if quantity <= 0 or quantity < min(MIN_ORDER_QUANTITY, gap):
                continue
            line_cost = round(quantity * f["unit_cost"], 2)
            remaining = round(remaining - line_cost, 2)
            items.append({
                "item_sku": f["item_sku"],
                "item_name": f["item_name"],
                "trend": f["trend"],
                "on_order": _on_order(f["item_sku"]),
                "demand_gap": gap,
                "quantity": quantity,
                "unit_cost": f["unit_cost"],
                "line_cost": line_cost,
                "lead_time_days": f["lead_time_days"],
            })

    total = round(sum(i["line_cost"] for i in items), 2)
    return {
        "budget": budget,
        "max_budget": max_budget,
        "total_cost": total,
        "remaining_budget": round(budget - total, 2),
        "items": items,
    }

@app.get("/api/restocking/orders", response_model=List[RestockOrder])
def get_restock_orders():
    """Submitted restocking orders, newest first."""
    with restock_orders_lock:
        return list(reversed(restock_orders))

@app.post("/api/restocking/orders", response_model=RestockOrder, status_code=201)
def create_restock_order(request: CreateRestockOrderRequest):
    """Submit a restocking order.

    Prices and lead times come from the forecast data, not the request, so a
    client can't change what an order costs. Expected delivery is the submit
    time plus the longest lead time in the order, since the order arrives
    complete only when its slowest item does.
    """
    if not request.items:
        raise HTTPException(status_code=400, detail="Order must contain at least one item")

    skus = [item.item_sku for item in request.items]
    if len(skus) != len(set(skus)):
        raise HTTPException(status_code=400, detail="Each SKU may appear only once per order")

    by_sku = {f["item_sku"]: f for f in demand_forecasts}
    with restock_orders_lock:
        lines = []
        for item in request.items:
            forecast = by_sku.get(item.item_sku)
            if forecast is None:
                raise HTTPException(status_code=400, detail=f"Unknown SKU: {item.item_sku}")
            if item.quantity <= 0:
                raise HTTPException(status_code=400, detail=f"Quantity must be positive for {item.item_sku}")
            # Enforce the same rule the recommendations use, so the API can't be
            # used to over-order (double-click, second tab, direct call).
            remaining = _demand_gap(forecast)
            if item.quantity > remaining:
                raise HTTPException(
                    status_code=409,
                    detail=f"{item.item_sku}: {item.quantity} requested but only {remaining} still needed",
                )
            lines.append({
                "item_sku": forecast["item_sku"],
                "item_name": forecast["item_name"],
                "quantity": item.quantity,
                "unit_cost": forecast["unit_cost"],
                "line_cost": round(item.quantity * forecast["unit_cost"], 2),
                "lead_time_days": forecast["lead_time_days"],
            })

        submitted = datetime.now().replace(microsecond=0)
        lead_time = max(line["lead_time_days"] for line in lines)
        # Numbering follows list length. That holds while orders are never
        # removed; switch to a counter if cancellation is ever added.
        sequence = len(restock_orders) + 1
        order = {
            "id": f"RST-{sequence}",
            "order_number": f"RST-{submitted.year}-{sequence:04d}",
            "items": lines,
            "total_cost": round(sum(line["line_cost"] for line in lines), 2),
            "status": "Submitted",
            "submitted_at": submitted.isoformat(),
            "lead_time_days": lead_time,
            "expected_delivery": (submitted + timedelta(days=lead_time)).isoformat(),
        }
        restock_orders.append(order)
    return order

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8001)
