"""Synthetic ShopOrders through the pinned SDK; no provider requests leave the process."""

import json
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import requests
from click.testing import CliRunner

from target_exact.client import ExactSink
from target_exact.sinks import ShopOrdersSink
from target_exact.target import TargetExact

ITEM = "11111111-1111-4111-8111-111111111111"
WAREHOUSE = "22222222-2222-4222-8222-222222222222"
SHOP_ORDER = "33333333-3333-4333-8333-333333333333"


def order(line_id=900001, **fields):
    return {
        "id": line_id,
        "externalId": line_id,
        "product_remoteId": ITEM,
        "plannedQuantity": 12,
        "warehouse_remoteId": WAREHOUSE,
        "delivery_date": "2026-12-21T00:00:00Z",
        **fields,
    }


@pytest.fixture
def target_environment(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        "hotglue_singer_sdk.target_sdk.target.SignalListenerThread.start", lambda self: None,
    )
    monkeypatch.setattr(
        "hotglue_singer_sdk.target_sdk.target.signal.signal", lambda *args: None,
    )
    monkeypatch.setattr(ExactSink, "authenticator", property(
        lambda self: SimpleNamespace(auth_headers={}),
    ))
    path = tmp_path / "synthetic-config.json"
    path.write_text(json.dumps({"current_division": 123}))

    def request(**kwargs):
        assert kwargs["method"] == "POST"
        assert kwargs["url"].endswith("/123/manufacturing/ShopOrders")
        requests.Request(
            kwargs["method"], kwargs["url"], json=kwargs["json"],
        ).prepare()
        response = requests.Response()
        response.status_code = 201
        response._content = (
            '<entry xmlns:m="urn:m" xmlns:d="urn:d"><content><m:properties>'
            f'<d:ID m:type="Edm.Guid">{SHOP_ORDER}</d:ID>'
            '</m:properties></content></entry>'
        ).encode()
        return response

    http = Mock(side_effect=request)
    monkeypatch.setattr(requests, "request", http)
    return path, http


def make_sink(path):
    return ShopOrdersSink(
        TargetExact(config=[str(path)]), "ShopOrders",
        {"type": "object", "properties": {}}, ["id"],
    )


@pytest.mark.parametrize("parent_id", [800001, "800001"])
def test_sdk_bookmarks_each_line_with_parent_without_leaking_metadata(target_environment, parent_id):
    path, http = target_environment
    sink = make_sink(path)
    for line_id in (900001, 900002):
        sink.process_record(order(
            line_id, production_order_id=parent_id, transaction_date="2026-12-18T12:00:00+02:00",
        ), {})

    bookmarks = sink.latest_state["bookmarks"]["ShopOrders"]
    assert [(b["externalId"], b["id"], b["success"], b["customData"]) for b in bookmarks] == [
        (line_id, SHOP_ORDER, True, {
            "production_order_id": "800001",
        }) for line_id in (900001, 900002)
    ]
    assert [call.kwargs["json"] for call in http.call_args_list] == [{
        "Item": ITEM, "PlannedQuantity": 12, "Warehouse": WAREHOUSE,
        "PlannedDate": "2026-12-21T00:00:00Z", "YourRef": line_id,
        "EntryDate": "2026-12-18T10:00:00.000000Z",
    } for line_id in (900001, 900002)]


def test_legacy_record_does_not_inherit_previous_records_metadata(target_environment):
    path, http = target_environment
    sink = make_sink(path)
    context = {"source": "synthetic"}
    sink.process_record(order(production_order_id=800001), context)
    sink.process_record(order(900002, transaction_date=datetime(2026, 12, 18, 10)), context)
    assert context == {"source": "synthetic"}
    bookmark = sink.latest_state["bookmarks"]["ShopOrders"][-1]
    assert bookmark["success"] is True
    assert bookmark["externalId"] == 900002
    assert "customData" not in bookmark
    assert http.call_args.kwargs["json"] == {
        "Item": ITEM, "PlannedQuantity": 12, "Warehouse": WAREHOUSE,
        "PlannedDate": "2026-12-21T00:00:00Z", "YourRef": 900002,
        "EntryDate": "2026-12-18T10:00:00.000000Z",
    }


@pytest.mark.parametrize("fields", [
    {"production_order_id": None}, {"production_order_id": " "}, {"production_order_id": False},
    {"production_order_id": []}, {"production_order_id": 800001, "id": None},
    {"production_order_id": 800001, "id": ""}, {"production_order_id": 800001, "id": {}},
])
def test_incomplete_identity_fails_before_posting(target_environment, fields):
    path, http = target_environment
    sink = make_sink(path)
    sink.process_record(order(**fields), {})
    bookmark = sink.latest_state["bookmarks"]["ShopOrders"][-1]
    assert bookmark["success"] is False
    assert "customData" not in bookmark
    http.assert_not_called()


def test_failed_post_does_not_emit_successful_identity(target_environment):
    path, http = target_environment
    http.side_effect = requests.exceptions.ConnectionError("Synthetic failure")
    sink = make_sink(path)
    sink.process_record(order(production_order_id=800001), {})
    bookmark = sink.latest_state["bookmarks"]["ShopOrders"][-1]
    assert bookmark["success"] is False
    assert bookmark["externalId"] == "900001"
    assert "id" not in bookmark
    assert "customData" not in bookmark
    http.assert_called_once()


@pytest.mark.parametrize("x_hotglue", [
    {},
    {"target_state_fields": ["production_order_id", "trace_id"], "target_state_include_hash": True},
])
@pytest.mark.parametrize("external_id_field", ["externalId", "externalid"])
@pytest.mark.parametrize("date_format", [{}, {"format": "date-time"}])
def test_cli_emits_custom_data_in_singer_state(target_environment, date_format, external_id_field, x_hotglue):
    path, http = target_environment
    record = order(
        production_order_id=800001, trace_id="synthetic",
        transaction_date="2026-12-18T10:00:00Z",
    )
    record[external_id_field] = record.pop("externalId")
    messages = [
        {"type": "SCHEMA", "stream": "ShopOrders", "key_properties": ["id"],
         "x-hotglue": x_hotglue,
         "schema": {"type": "object", "properties": {
             "id": {"type": "integer"},
             external_id_field: {"type": "integer"},
             "production_order_id": {"type": "integer"},
             "trace_id": {"type": "string"},
             "product_remoteId": {"type": "string"},
             "plannedQuantity": {"type": "integer"},
             "warehouse_remoteId": {"type": "string"},
             "delivery_date": {"type": "string", **date_format},
             "transaction_date": {"type": "string", **date_format},
         }}},
        {"type": "RECORD", "stream": "ShopOrders",
         "record": record},
    ]
    result = CliRunner().invoke(
        TargetExact.cli, ["--config", str(path)],
        input="\n".join(json.dumps(message) for message in messages) + "\n",
    )
    assert result.exit_code == 0, result.output
    states = [json.loads(line) for line in result.output.splitlines() if line.startswith("{")]
    bookmarks = [
        bookmark for message in states
        for bookmark in message.get("bookmarks", {}).get("ShopOrders", [])
    ]
    expected_custom_data = {"production_order_id": "800001"}
    if x_hotglue:
        expected_custom_data.update(trace_id="synthetic", hash=bookmarks[-1]["hash"])
    assert bookmarks[-1]["customData"] == expected_custom_data
    assert bookmarks[-1]["id"] == SHOP_ORDER
    assert bookmarks[-1]["externalId"] == 900001
    assert bookmarks[-1]["success"] is True
    assert http.call_args.kwargs["json"] == {
        "Item": ITEM, "PlannedQuantity": 12, "Warehouse": WAREHOUSE,
        "PlannedDate": "2026-12-21T00:00:00Z", "YourRef": 900001,
        "EntryDate": "2026-12-18T10:00:00.000000Z",
    }
    http.assert_called_once()


def test_correlation_does_not_change_existing_sdk_replay_identity(target_environment):
    path, http = target_environment
    sink = make_sink(path)
    sink.process_record(order(), {})
    sink.process_record(order(production_order_id=800001), {})
    http.assert_called_once()
    assert sink.latest_state["summary"]["ShopOrders"]["existing"] == 1
    assert sink.latest_state["bookmarks"]["ShopOrders"][-1]["id"] == SHOP_ORDER
