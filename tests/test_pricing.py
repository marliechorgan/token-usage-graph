"""Dated list prices: the right rate for the day, and an honest blank when there is no published rate."""

from __future__ import annotations

from datetime import date

import pytest

from token_usage_graph import pricing

MTOK = 1_000_000


def usd(model, day, **kwargs):
    fields = {"inp": 0, "cache_write": 0, "cache_write_1h": 0, "cache_read": 0, "output": 0, **kwargs}
    return pricing.price_row(model, day, fields["inp"], fields["cache_write"], fields["cache_write_1h"],
                             fields["cache_read"], fields["output"])


@pytest.fixture(autouse=True)
def _clear():
    pricing.reset_unpriced()
    yield
    pricing.reset_unpriced()


class TestDatedPrices:
    """OpenAI changed prices mid-window; a July token must not be valued at a September rate."""

    def test_gpt_5_6_sol_before_and_after_the_august_promotion(self):
        before = usd("gpt-5.6-sol", date(2026, 7, 16), inp=MTOK)
        after = usd("gpt-5.6-sol", date(2026, 8, 21), inp=MTOK)
        assert before == pytest.approx(5.0)
        assert after == pytest.approx(4.0)

    def test_gpt_5_6_sol_output_price_also_moves(self):
        assert usd("gpt-5.6-sol", date(2026, 7, 16), output=MTOK) == pytest.approx(30.0)
        assert usd("gpt-5.6-sol", date(2026, 9, 1), output=MTOK) == pytest.approx(20.0)

    def test_the_cut_applies_from_its_effective_day_not_before(self):
        assert usd("gpt-5.6-terra", date(2026, 7, 29), inp=MTOK) == pytest.approx(2.50)
        assert usd("gpt-5.6-terra", date(2026, 7, 30), inp=MTOK) == pytest.approx(2.00)

    def test_a_permanent_cut_stays_cut(self):
        assert usd("gpt-5.6-luna", date(2026, 7, 1), output=MTOK) == pytest.approx(6.0)
        assert usd("gpt-5.6-luna", date(2027, 1, 1), output=MTOK) == pytest.approx(1.20)

    def test_anthropic_models_have_one_price_for_their_whole_life(self):
        early = usd("claude-opus-5", date(2026, 2, 1), inp=MTOK)
        late = usd("claude-opus-5", date(2026, 9, 12), inp=MTOK)
        assert early == late == pytest.approx(5.0)


class TestRates:
    def test_cache_reads_use_the_model_specific_rate(self):
        # Fable 5.1 reads at 0.025x input, every other Claude model at 0.1x.
        assert usd("claude-fable-5-1", date(2026, 9, 1), cache_read=MTOK) == pytest.approx(0.25)
        assert usd("claude-fable-5", date(2026, 9, 1), cache_read=MTOK) == pytest.approx(1.00)
        assert usd("claude-opus-5", date(2026, 9, 1), cache_read=MTOK) == pytest.approx(0.50)

    def test_cache_writes_bill_by_tier(self):
        one_hour = usd("claude-opus-5", date(2026, 9, 1), cache_write=MTOK, cache_write_1h=MTOK)
        five_minute = usd("claude-opus-5", date(2026, 9, 1), cache_write=MTOK)
        assert one_hour == pytest.approx(10.0)   # 2x input
        assert five_minute == pytest.approx(6.25)  # 1.25x input

    def test_a_model_is_not_priced_as_the_shorter_id_it_starts_with(self):
        assert usd("claude-opus-5-5", date(2026, 10, 1), inp=MTOK) == pytest.approx(4)
        assert usd("claude-opus-5-5-20261001", date(2026, 10, 1), cache_read=MTOK) == pytest.approx(0.20)
        assert usd("claude-sonnet-5-5", date(2026, 10, 1), cache_read=MTOK) == pytest.approx(0.10)
        assert usd("claude-haiku-5-5", date(2026, 10, 1), output=MTOK) == pytest.approx(0.50)
        assert usd("claude-opus-5", date(2026, 10, 1), inp=MTOK) == pytest.approx(5)

    def test_a_dated_snapshot_id_matches_its_family(self):
        assert usd("claude-haiku-4-5-20251001", date(2026, 9, 1), inp=MTOK) == pytest.approx(1.0)
        assert usd("claude-sonnet-4-5-20250929", date(2026, 9, 1), inp=MTOK) == pytest.approx(3.0)

    def test_retired_models_keep_their_published_rate(self):
        assert usd("claude-3-5-haiku-latest", date(2025, 12, 1), inp=MTOK) == pytest.approx(0.80)
        assert usd("claude-3-7-sonnet-latest", date(2025, 12, 1), output=MTOK) == pytest.approx(15.0)


class TestUnpriced:
    """A model with no published rate is reported, never valued at a neighbour's price."""

    def test_an_unknown_model_is_not_given_a_number(self):
        assert usd("some-model-released-next-year", date(2026, 9, 1), inp=MTOK) == 0.0

    def test_an_unrecorded_model_is_not_priced_as_if_it_were_known(self):
        assert usd("unknown", date(2026, 9, 1), inp=MTOK, output=MTOK) == 0.0

    def test_unpriced_volume_is_tallied_for_reporting(self):
        usd("codex-auto-review", date(2026, 9, 1), inp=1000, output=500)
        usd("mystery", date(2026, 9, 1), inp=7)
        assert pricing.unpriced_models() == {"codex-auto-review": 1500, "mystery": 7}

    def test_every_deliberately_unpriced_model_carries_a_reason(self):
        for model, reason in pricing.KNOWN_UNPRICED.items():
            assert pricing.price_for(model) is None, f"{model} should have no price"
            assert len(reason) > 20


def test_every_price_entry_cites_a_source():
    for model, entries in pricing.PRICES.items():
        for entry in entries:
            assert entry.source, f"{model} has a price with no source"
            assert entry.input >= 0 and entry.output >= 0 and entry.cache_read >= 0


def test_dated_entries_are_ordered_oldest_first():
    for model, entries in pricing.PRICES.items():
        dated = [e.since for e in entries if e.since]
        assert dated == sorted(dated), f"{model} price history is out of order"
        assert entries[0].since is None, f"{model} needs an undated launch price first"
