"""Model prices for estimating what a build cost, USD per 1M tokens (equal to millionths of a dollar per token).

eu-north-1, on demand, read 2026-12-21 (Nova: 2026-12-22) from the AWS price list:
https://pricing.us-east-1.amazonaws.com/offers/v1.0/aws/AmazonBedrock/current/eu-north-1/index.json
https://pricing.us-east-1.amazonaws.com/offers/v1.0/aws/AmazonBedrockFoundationModels/current/eu-north-1/index.json

A model that isn't listed has no estimate: its tokens are still saved. Add it here with a confirmed price.
"""

PRICES = {
    "eu.amazon.nova-2-lite-v1:0": {"input": 0.363, "output": 2.992, "cache_read": 0.09075, "cache_write": 0.0},
    "moonshotai.kimi-k2.5": {"input": 0.72, "output": 3.60, "cache_read": 0.72, "cache_write": 0.72},
    "eu.anthropic.claude-sonnet-4-6": {"input": 3.30, "output": 16.50, "cache_read": 0.33, "cache_write": 4.125},
}


def cost_micros(model: str, counts: dict) -> int | None:
    """The estimated cost in millionths of a US dollar, or None for a model without a price."""
    price = PRICES.get(model)
    return None if price is None else round(sum(counts[name] * price[name] for name in price))
