"""Normalise CLI usage receipts; absent or invalid meters are never zero spend."""
import json
import math
import os
from decimal import Decimal


def number(value):
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(value) and value >= 0)


def count(value):
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def unavailable():
    return {"status": "unavailable", "source": None, "model": None,
            "input_tokens": None, "output_tokens": None, "cached_input_tokens": None,
            "cache_creation_input_tokens": None, "total_tokens": None}


def extract(engine, text, model=None, rates=None, complete=True):
    events = []
    try:
        data = json.loads(text)
        events = data if isinstance(data, list) else [data]
    except ValueError:
        for line in text.splitlines():
            try:
                events.append(json.loads(line))
            except ValueError:
                pass
    events = [e for e in events if isinstance(e, dict)]
    usage = unavailable()
    cost = {"status": "unavailable", "amount_usd": None, "currency": "USD", "rate_card": None}
    if engine == "claude":
        receipts = [e for e in events if e.get("type") == "result"]
        if not receipts:
            return usage, cost
        receipt = receipts[-1]  # final usage is cumulative, never add modelUsage again
        raw = receipt.get("usage")
        if isinstance(raw, dict):
            fresh = count(raw.get("input_tokens"))
            cached = count(raw.get("cache_read_input_tokens", 0))
            created = count(raw.get("cache_creation_input_tokens", 0))
            output = count(raw.get("output_tokens"))
            total_input = fresh + cached + created if None not in (fresh, cached, created) else None
            models = receipt.get("modelUsage")
            usage.update(status="reported" if total_input is not None and output is not None else "partial",
                         source="claude.result", model=next(iter(models)) if isinstance(models, dict) and len(models) == 1 else model,
                         input_tokens=total_input, output_tokens=output,
                         cached_input_tokens=cached, cache_creation_input_tokens=created,
                         total_tokens=total_input + output if total_input is not None and output is not None else None)
        amount = receipt.get("total_cost_usd")
        if number(amount):
            cost.update(status="reported", amount_usd=amount)
    else:
        receipts = [e for e in events if e.get("type") == "turn.completed" and isinstance(e.get("usage"), dict)]
        if not receipts:
            return usage, cost
        values = {key: [count(e["usage"].get(key, 0 if key == "cached_input_tokens" else None))
                        for e in receipts] for key in ("input_tokens", "output_tokens", "cached_input_tokens")}
        sums = {key: sum(items) if None not in items else None for key, items in values.items()}
        good = all(value is not None for value in sums.values())
        good = good and sums["cached_input_tokens"] <= sums["input_tokens"]
        # A killed/failed turn can incur unreported spend after earlier complete turns.
        usage.update(status="reported" if good and complete else "partial", source="codex.turn.completed",
                     model=model, cache_creation_input_tokens=0, **sums,
                     total_tokens=sums["input_tokens"] + sums["output_tokens"] if good else None)
        rate = (rates or {}).get(model)
        if good and complete and isinstance(rate, dict):
            keys = ("input_usd_per_million", "cached_input_usd_per_million", "output_usd_per_million")
            if all(number(rate.get(k)) for k in keys):
                fresh = sums["input_tokens"] - sums["cached_input_tokens"]
                amount = (Decimal(fresh) * Decimal(str(rate[keys[0]]))
                          + Decimal(sums["cached_input_tokens"]) * Decimal(str(rate[keys[1]]))
                          + Decimal(sums["output_tokens"]) * Decimal(str(rate[keys[2]]))) / Decimal(1000000)
                cost.update(status="estimated", amount_usd=float(amount), rate_card=rate.get("id"))
    return usage, cost


def from_file(engine, path, complete=True):
    rates = {}
    rate_path = os.environ.get("AGENT_PRICING_FILE")
    if rate_path:
        try:
            with open(rate_path) as handle:
                rates = json.load(handle).get("models", {})
        except (OSError, ValueError, AttributeError):
            pass  # preserve usage, but don't invent a cost when pricing is unreadable
    model = os.environ.get("AGENT_CODEX_MODEL") if engine == "codex" else os.environ.get("ANTHROPIC_MODEL")
    with open(path, errors="replace") as handle:
        return extract(engine, handle.read(), model, rates, complete)


# Embedded schemas keep installed runners compatible with the shipped contracts.
USAGE_SCHEMA = {'type': ['object', 'null'],
 'additionalProperties': False,
 'required': ['status',
              'source',
              'model',
              'input_tokens',
              'output_tokens',
              'cached_input_tokens',
              'cache_creation_input_tokens',
              'total_tokens'],
 'properties': {'status': {'type': 'string', 'enum': ['reported', 'partial', 'unavailable']},
                'source': {'type': ['string', 'null']},
                'model': {'type': ['string', 'null']},
                'input_tokens': {'type': ['integer', 'null'], 'minimum': 0},
                'output_tokens': {'type': ['integer', 'null'], 'minimum': 0},
                'cached_input_tokens': {'type': ['integer', 'null'], 'minimum': 0},
                'cache_creation_input_tokens': {'type': ['integer', 'null'], 'minimum': 0},
                'total_tokens': {'type': ['integer', 'null'], 'minimum': 0}}}

COST_SCHEMA = {'type': ['object', 'null'],
 'additionalProperties': False,
 'required': ['status', 'amount_usd', 'currency', 'rate_card'],
 'properties': {'status': {'type': 'string', 'enum': ['reported', 'estimated', 'unavailable']},
                'amount_usd': {'type': ['number', 'null'], 'minimum': 0},
                'currency': {'const': 'USD'},
                'rate_card': {'type': ['string', 'null']}}}

BUDGET_SCHEMA = {'type': ['object', 'null'],
 'additionalProperties': False,
 'properties': {'status': {'type': 'string',
                           'enum': ['admitted',
                                    'blocked',
                                    'disabled',
                                    'reserved',
                                    'running',
                                    'settled',
                                    'unknown',
                                    'released']},
                'reason': {'type': ['string', 'null']},
                'enforcement': {'type': 'string', 'enum': ['cli_estimate', 'admission_only']},
                'exceeded': {'type': 'boolean'},
                'cost_status': {'type': 'string'},
                'max_cost_usd': {'type': ['number', 'null'], 'minimum': 0},
                'reserved_usd': {'type': ['number', 'null'], 'minimum': 0},
                'amount_usd': {'type': ['number', 'null'], 'minimum': 0},
                'day': {'type': 'string'},
                'resets_at': {'type': 'string'},
                'project': {'type': 'string'},
                'task_id': {'type': 'string'},
                'engine': {'type': 'string'},
                'updated_at': {'type': 'string'},
                'timezone': {'type': 'string'},
                'reset_hour': {'type': 'integer', 'minimum': 0, 'maximum': 23},
                'settled_day': {'type': 'string'},
                'reconciled_by': {'type': 'string', 'enum': ['operator']}}}

TASK_BUDGET_SCHEMA = {'type': 'object',
 'additionalProperties': False,
 'required': ['max_cost_usd'],
 'properties': {'max_cost_usd': {'type': 'number', 'minimum': 0}},
 'description': 'Tightens the configured per-run cap; cannot raise the shared budget.'}

