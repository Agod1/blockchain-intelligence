import os
import sqlite3
from datetime import datetime
from flask import Flask, jsonify, request, Response  
from flask_cors import CORS
from flask_swagger_ui import get_swaggerui_blueprint
import json as pyjson                                  

from db_init import ensure_db
from queries import query_top_counterparties, get_address_stats, get_distinct_currencies

DB_PATH = os.getenv("DB_PATH", os.path.join(os.path.dirname(__file__), "..", "data", "app.db"))

def _openapi_spec():
    return pyjson.loads(r'''
    {
      "openapi": "3.0.3",
      "info": {
        "title": "Blockchain Intelligence API",
        "version": "1.0.0",
        "description": "Top 10 counterparties for a given address"
      },
      "servers": [{"url": "/"}],
      "paths": {
        "/health": {
          "get": {
            "summary": "Health check",
            "responses": {
              "200": {
                "description": "OK",
                "content": {
                  "application/json": {
                    "schema": {
                      "type": "object",
                      "properties": { "status": { "type": "string" } }
                    }
                  }
                }
              }
            }
          }
        },
        "/currencies": {
          "get": {
            "summary": "List distinct currency symbols",
            "responses": {
              "200": {
                "description": "List of symbols",
                "content": {
                  "application/json": {
                    "schema": {
                      "type": "object",
                      "properties": {
                        "currencies": { "type": "array", "items": { "type": "string" } }
                      }
                    }
                  }
                }
              }
            }
          }
        },
        "/address/{address}": {
          "get": {
            "summary": "Address stats",
            "parameters": [
              { "name": "address", "in": "path", "required": true, "schema": { "type": "string" } }
            ],
            "responses": {
              "200": { "description": "Stats payload", "content": { "application/json": { "schema": { "$ref": "#/components/schemas/AddressStats" } } } },
              "404": { "description": "Not found", "content": { "application/json": { "schema": { "$ref": "#/components/schemas/Error" } } } }
            }
          }
        },
        "/counterparties": {
          "get": {
            "summary": "Top 10 counterparties",
            "parameters": [
              { "name": "address", "in": "query", "required": true, "schema": { "type": "string" } },
              { "name": "direction", "in": "query", "required": false, "schema": { "type": "string", "enum": ["inbound","outbound","both"] }, "description": "Default both" },
              { "name": "currency", "in": "query", "required": false, "schema": { "type": "string" } },
              { "name": "since", "in": "query", "required": false, "schema": { "type": "string", "format": "date-time" } },
              { "name": "until", "in": "query", "required": false, "schema": { "type": "string", "format": "date-time" } }
            ],
            "responses": {
              "200": {
                "description": "Top counterparties",
                "content": {
                  "application/json": {
                    "schema": {
                      "type": "object",
                      "properties": {
                        "address": { "type": "string" },
                        "direction": { "type": "string" },
                        "currency": { "type": ["string","null"] },
                        "since": { "type": ["string","null"] },
                        "until": { "type": ["string","null"] },
                        "items": { "type": "array", "items": { "$ref": "#/components/schemas/CounterpartyItem" } }
                      }
                    }
                  }
                }
              },
              "400": { "description": "Bad request", "content": { "application/json": { "schema": { "$ref": "#/components/schemas/Error" } } } }
            }
          }
        }
      },
      "components": {
        "schemas": {
          "CounterpartyItem": {
            "type": "object",
            "properties": {
              "counterparty": { "type": "string" },
              "total_amount": { "type": "number" },
              "tx_count": { "type": "integer" },
              "direction_breakdown": {
                "type": "object",
                "properties": {
                  "inbound_sum": { "type": "number" },
                  "outbound_sum": { "type": "number" }
                }
              },
              "currency": { "type": ["string","null"] },
              "attribution": {
                "type": "object",
                "properties": {
                  "label": { "type": ["string","null"] },
                  "address_type": { "type": ["string","null"] }
                }
              }
            }
          },
          "AddressStats": {
            "type": "object",
            "properties": {
              "address": { "type": "string" },
              "total_inbound": { "type": "number" },
              "total_outbound": { "type": "number" },
              "first_seen": { "type": ["string","null"] },
              "last_seen": { "type": ["string","null"] },
              "distinct_counterparties": { "type": "integer" },
              "attribution": {
                "type": "object",
                "properties": {
                  "label": { "type": ["string","null"] },
                  "address_type": { "type": ["string","null"] }
                }
              }
            }
          },
          "Error": {
            "type": "object",
            "properties": { "error": { "type": "string" } }
          }
        }
      }
    }
    ''')


def get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def create_app():
    app = Flask(__name__)
    CORS(app)
    ensure_db(DB_PATH)

    @app.get("/health")
    def health():
        return jsonify({"status": "ok"})

    @app.get("/currencies")
    def currencies():
        with get_conn() as conn:
            return jsonify({"currencies": get_distinct_currencies(conn)})

    @app.get("/address/<address>")
    def address_stats(address: str):
        with get_conn() as conn:
            stats = get_address_stats(conn, address)
        if stats is None:
            return jsonify({"error": "Address not found in any transaction."}), 404
        return jsonify(stats)

    @app.get("/counterparties")
    def counterparties():
        address = request.args.get("address")
        if not address:
            return jsonify({"error": "address is required"}), 400

        direction = request.args.get("direction", "both")
        if direction not in {"inbound", "outbound", "both"}:
            return jsonify({"error": "direction must be inbound, outbound, or both"}), 400

        currency = request.args.get("currency")
        since = request.args.get("since")
        until = request.args.get("until")

        def parse_ts(ts: str | None) -> str | None:
            if not ts:
                return None
            try:
                dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
                return dt.isoformat()
            except Exception:
                raise ValueError(f"Invalid ISO-8601 timestamp: {ts}")

        try:
            since_iso = parse_ts(since)
            until_iso = parse_ts(until)
        except ValueError as e:
            return jsonify({"error": str(e)}), 400

        with get_conn() as conn:
            items = query_top_counterparties(
                conn=conn,
                address=address,
                direction=direction,  # type: ignore
                currency=currency,
                since=since_iso,
                until=until_iso,
                limit=10,
            )
        return jsonify({
            "address": address,
            "direction": direction,
            "currency": currency,
            "since": since_iso,
            "until": until_iso,
            "items": items
        })

    @app.get("/openapi.json")
    def openapi_json():
        # Use explicit serialization to avoid any edge-case with jsonify on nested structures
        return Response(
            pyjson.dumps(_openapi_spec(), ensure_ascii=False),
            mimetype="application/json"
        )

    SWAGGER_URL = "/docs"
    API_URL = "/openapi.json"
    swaggerui_blueprint = get_swaggerui_blueprint(
        SWAGGER_URL,
        API_URL,
        config={"app_name": "Blockchain Intelligence API"}
    )
    app.register_blueprint(swaggerui_blueprint, url_prefix=SWAGGER_URL)

    return app

app = create_app()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=8000, debug=True)
