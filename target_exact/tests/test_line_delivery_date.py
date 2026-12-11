"""Offline checks for line dates; purchasing factors are supplied by the caller."""

import json
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import requests

from target_exact.client import ExactSink
from target_exact.sinks import BuyOrdersSink
from target_exact.target import TargetExact

SUPPLIER = "11111111-1111-4111-8111-111111111111"
ITEM = "22222222-2222-4222-8222-222222222222"
ORDER = "33333333-3333-4333-8333-333333333333"
HEADER_DATE = "2026-12-10T00:00:00.000000Z"
LINE_DATE = "2026-12-11T00:00:00.000000Z"


def order(line_fields=None):
    return {
        "id": 900001,
        "supplier_remoteId": SUPPLIER,
        "transaction_date": datetime(2026, 12, 7, 10),
        "created_at": "2026-12-10T00:00:00Z",
        "line_items": json.dumps([{
            "product_remoteId": ITEM, "quantity": 100, "lot_size": 10,
            "sub_total_price": 250, **(line_fields or {}),
        }]),
    }


@pytest.fixture
def make_sink(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "hotglue_singer_sdk.target_sdk.target.SignalListenerThread.start", lambda self: None,
    )
    monkeypatch.setattr(
        "hotglue_singer_sdk.target_sdk.target.signal.signal", lambda *args: None,
    )
    monkeypatch.setattr(ExactSink, "authenticator", property(
        lambda self: SimpleNamespace(auth_headers={}),
    ))

    def make(config=None):
        path = tmp_path / "synthetic-config.json"
        path.write_text(json.dumps({
            "current_division": 123, "warehouse_uuid": ORDER, **(config or {}),
        }))
        target = TargetExact(config=[str(path)])
        sink = BuyOrdersSink(target, "BuyOrders", {"type": "object", "properties": {}}, ["id"])
        sink.request_api = Mock(side_effect=AssertionError("Unexpected provider request"))
        return sink

    return make


@pytest.mark.parametrize("config", [{}, {"export_line_delivery_date": False},
                                    {"export_line_delivery_date": True}])
@pytest.mark.parametrize("line_fields", [{}, {"receipt_date": None}, {"receipt_date": ""},
                                         {"receipt_date": LINE_DATE}])
def test_flag_selects_line_date_without_changing_header_quantity_or_price(make_sink, config, line_fields):
    sink = make_sink(config)
    payload = sink.preprocess_record(order(line_fields), {})
    expected_date = LINE_DATE if config.get("export_line_delivery_date") and line_fields.get("receipt_date") else HEADER_DATE
    assert payload == {
        "OrderDate": "2026-12-07T10:00:00.000000Z",
        "Supplier": SUPPLIER,
        "OrderNumber": 900001,
        "ReceiptDate": HEADER_DATE,
        "buy_order_remoteId": None,
        "PurchaseOrderLines": [{
            "Item": ITEM, "QuantityInPurchaseUnits": 10, "UnitPrice": 25,
            "ReceiptDate": expected_date,
        }],
    }
    sink.request_api.assert_not_called()


@pytest.mark.parametrize("enabled", [False, True])
def test_missing_header_date_does_not_invent_a_date(make_sink, enabled):
    sink = make_sink({"export_line_delivery_date": enabled})
    record = order({"receipt_date": LINE_DATE})
    record.pop("created_at")
    payload = sink.preprocess_record(record, {})
    assert "ReceiptDate" not in payload
    assert payload["PurchaseOrderLines"][0]["ReceiptDate"] == (LINE_DATE if enabled else None)


@pytest.mark.parametrize("transaction_date", [
    datetime(2026, 12, 7, 10),
    "2026-12-07T10:00:00Z",
    "2026-12-07T10:00:00+00:00",
])
@pytest.mark.parametrize("enabled", [False, True])
def test_flagged_date_reaches_exact_without_lookup_requests(make_sink, monkeypatch, enabled, transaction_date):
    sink = make_sink({"export_line_delivery_date": enabled})
    monkeypatch.delattr(sink, "request_api")
    captured = []

    def request(**kwargs):
        captured.append(kwargs)
        assert kwargs["method"] == "POST"
        assert kwargs["url"].endswith("/123/purchaseorder/PurchaseOrders")
        response = requests.Response()
        response.status_code = 201
        response._content = (
            '<entry xmlns:m="urn:m" xmlns:d="urn:d"><content><m:properties>'
            f'<d:PurchaseOrderID m:type="Edm.Guid">{ORDER}</d:PurchaseOrderID>'
            '</m:properties></content></entry>'
        ).encode()
        return response

    monkeypatch.setattr(requests, "request", request)
    record = order({"receipt_date": LINE_DATE})
    record["transaction_date"] = transaction_date
    payload = sink.preprocess_record(record, {})
    assert sink.upsert_record(payload, {}) == (ORDER, True, {})
    assert len(captured) == 1
    sent = captured[0]["json"]
    assert sent["OrderDate"] == "2026-12-07T10:00:00.000000Z"
    assert sent["ReceiptDate"] == HEADER_DATE
    assert sent["Warehouse"] == ORDER
    assert sent["PurchaseOrderLines"] == [{
        "Item": ITEM, "QuantityInPurchaseUnits": 10, "UnitPrice": 25,
        "ReceiptDate": LINE_DATE if enabled else HEADER_DATE,
    }]


def test_invalid_order_date_does_not_send_an_exact_request(make_sink):
    sink = make_sink()
    record = order()
    record["transaction_date"] = "not-a-date"
    with pytest.raises(ValueError):
        sink.preprocess_record(record, {})
    sink.request_api.assert_not_called()
