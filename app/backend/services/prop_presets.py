"""Prop-firm rule sets for manual sessions (FXR_V2_SPEC.md section 4, G6).

A session stores a `PropRules` (the user-facing rule builder's shape). This
module is the only place that turns it into propbt's own `PropRulesConfig`, so
the one rule engine (`propbt.engine.prop_rules.PropRulesTracker`) judges every
session, preset or custom. The "Topstep 50k" preset is *derived from*
`propbt/config/prop_rules.yaml`, never copied, so it cannot drift from the
automated backtest's Topstep rules; tests/test_prop_presets.py replays real and
synthetic Topstep sessions to prove the verdicts are identical to the pre-G6
ones.
"""
from __future__ import annotations

from typing import Dict, List, Optional

from app.backend import models
from propbt.config import PropRulesConfig, load_flat_by_et, load_prop_rules

TOPSTEP_50K = "topstep_50k"
CUSTOM = "custom"
PRESET_LABELS = {TOPSTEP_50K: "Topstep 50k"}


class UnknownPreset(ValueError):
    pass


R1_RULES_FILE = "prop_rules_r1.yaml"   # the frozen rule set a session saved before R2 was judged by


def _topstep_rules(cfg: PropRulesConfig, *, holding: bool, rules_file: str = "prop_rules.yaml") -> models.PropRules:
    flat_by = load_flat_by_et(rules_file)
    return models.PropRules(
        profit_target=cfg.profit_target,
        max_loss_type="eod_trailing",
        max_loss=cfg.mll_initial_offset,
        max_loss_locks_at_start=True,
        daily_loss_limit=cfg.daily_loss_limit,
        # round(): 0.55 * 100 is 55.00000000000001, and the tracker divides this by 100 again
        consistency_pct=None if cfg.consistency_max_pct is None else round(cfg.consistency_max_pct * 100, 9),
        max_contracts=cfg.max_open_contracts,
        micro_weight=cfg.micro_weight,
        # G10c: the faithful preset is flat by the close Topstep requires (prop_rules.yaml
        # `holding.flat_by_et`). `no_weekend` stays off: flat every trading day already covers it.
        no_overnight=bool(holding and flat_by),
        **({"close_time": flat_by} if holding and flat_by else {}),
    )


def legacy_topstep_rules() -> models.PropRules:
    """What the "Topstep 50k" preset was before G10c: the same numbers, no holding restriction
    (close_time at its 16:00 default, off). Sessions saved before then are judged by exactly
    this, so the legacy migration maps onto it rather than onto the current preset. R2: "the same
    numbers" are the frozen R1 ones (`prop_rules_r1.yaml`: 5 contracts flat, consistency 50%) -- a session
    saved before R2 keeps being judged by the rules it was played under."""
    return _topstep_rules(load_prop_rules(R1_RULES_FILE), holding=False, rules_file=R1_RULES_FILE)


def r1_topstep_rules() -> models.PropRules:
    """What the "Topstep 50k" preset was through R1 (the R1 numbers plus the 16:10 holding rule): the
    rules of every Topstep session created between G10c and R2."""
    return _topstep_rules(load_prop_rules(R1_RULES_FILE), holding=True, rules_file=R1_RULES_FILE)


def topstep_50k() -> models.PropPreset:
    cfg = load_prop_rules()
    # The preset's "locks at start" flag stands for the yaml's freeze rule; check
    # they mean the same thing rather than assume.
    locks = (
        cfg.mll_freeze_trigger_balance == cfg.start_balance + cfg.mll_initial_offset
        and cfg.mll_freeze_floor == cfg.start_balance
    )
    if not locks:
        raise RuntimeError("prop_rules.yaml's freeze rule no longer fits the preset model (freeze at the start balance)")
    return models.PropPreset(
        id=TOPSTEP_50K,
        label=PRESET_LABELS[TOPSTEP_50K],
        starting_balance=cfg.start_balance,
        rules=_topstep_rules(cfg, holding=True),
    )


def list_presets() -> List[models.PropPreset]:
    return [topstep_50k()]


def get_preset(preset_id: str) -> models.PropPreset:
    for p in list_presets():
        if p.id == preset_id:
            return p
    raise UnknownPreset(f"prop_ruleset must be one of {[p.id for p in list_presets()] + [CUSTOM]}, got {preset_id!r}")


def label_for(rules: models.PropRules, starting_balance: float) -> str:
    """The preset id when these rules are exactly that preset's on its own
    balance, else "custom" -- so the stored label can never misdescribe the rules."""
    for p in list_presets():
        if rules == p.rules and starting_balance == p.starting_balance:
            return p.id
        # The Topstep numbers a session saved before G10c was judged by (no holding rule) are
        # still "Topstep 50k": the id names the numbers, the restrictions are listed beside it.
        if p.id == TOPSTEP_50K and starting_balance == p.starting_balance and rules in (
            legacy_topstep_rules(), r1_topstep_rules(),
        ):
            return p.id
    return CUSTOM


def consistency_line(rules_cfg: Optional[PropRulesConfig] = None) -> dict:
    """The StatsResponse consistency fields for a scope judged by `rules_cfg` (None = no session rules)."""
    own = None if rules_cfg is None else rules_cfg.consistency_max_pct
    line = own if own is not None else load_prop_rules().consistency_max_pct
    assert line is not None, "prop_rules.yaml has no consistency rule"
    return {"consistency_limit_pct": round(line * 100, 9), "consistency_rule_off": rules_cfg is not None and own is None}


def engine_config(
    rules: models.PropRules, starting_balance: float, commissions: Optional[Dict[str, float]] = None
) -> PropRulesConfig:
    """propbt's tracker config for these rules. A trailing floor that "locks at
    start" freezes at the starting balance once it would reach it (Topstep:
    +2000 -> 52000 trigger, 50000 floor)."""
    trailing = rules.max_loss_type != "static"
    locks = trailing and rules.max_loss_locks_at_start
    return PropRulesConfig(
        start_balance=starting_balance,
        profit_target=rules.profit_target,
        mll_initial_offset=rules.max_loss,
        mll_freeze_trigger_balance=starting_balance + rules.max_loss if locks else None,
        mll_freeze_floor=starting_balance if locks else None,
        daily_loss_limit=rules.daily_loss_limit,
        consistency_max_pct=None if rules.consistency_pct is None else rules.consistency_pct / 100,
        max_open_contracts=rules.max_contracts,
        micro_weight=rules.micro_weight,
        commissions=dict(commissions or {}),
        mll_type=rules.max_loss_type,
        # G10c: the engine enforces the account's holding / news restrictions too (the
        # browser's sim broker has always applied them to a manual position).
        no_overnight=rules.no_overnight,
        no_weekend=rules.no_weekend,
        no_news=rules.no_news,
        news_window_minutes=rules.news_window_minutes,
        close_time=rules.close_time if (rules.no_overnight or rules.no_weekend) else None,
    )


def rules_for_saved_account(account: dict) -> Optional[models.PropRules]:
    """The rules of a saved account dict (after _migrate), None for a practice account."""
    raw = account.get("prop_rules")
    return models.PropRules.model_validate(raw) if raw else None


def legacy_rules(prop_ruleset: str) -> models.PropRules:
    """What a session saved before G6 (prop_ruleset only) was judged by."""
    if prop_ruleset == TOPSTEP_50K:
        # Not `topstep_50k().rules`: a session saved before G6 keeps what it was judged by.
        return legacy_topstep_rules()
    raise UnknownPreset(f"cannot resolve rules for saved prop_ruleset {prop_ruleset!r}")


# ---- G8: the prop-rules modal's rules table and restrictions checklist ----

_LOSS_TYPE_LABEL = {
    "static": "Static",
    "eod_trailing": "End-of-day trailing",
    "intraday_trailing": "Intraday trailing",
}


def _usd(v: float) -> str:
    return f"${v:,.0f}" if float(v).is_integer() else f"${v:,.2f}"


def position_cap_text(cap: Optional[float], micro_weight: float) -> str:
    """The cap as the rules table and the error messages say it: Topstep's "5 minis or 50 micros" when a
    micro weighs less than a contract, else a plain count."""
    if cap is None:
        return "None"
    if micro_weight < 1:
        return f"{cap:g} minis or {cap / micro_weight:g} micros, all instruments"
    return f"{cap:g} contracts, all instruments"


def rules_rows(cfg: PropRulesConfig, rules: models.PropRules) -> List[models.PropRuleRow]:
    """The rules table, read from the tracker's own config (`cfg`), so the
    modal shows exactly the numbers the verdict is judged by."""
    max_loss = f"{_usd(cfg.mll_initial_offset)} · {_LOSS_TYPE_LABEL.get(cfg.mll_type, cfg.mll_type)}"
    if cfg.mll_freeze_floor is not None:
        max_loss += f", locks at {_usd(cfg.mll_freeze_floor)}"
    return [
        models.PropRuleRow(key="profit_target", label="Profit target", value=_usd(cfg.profit_target)),
        models.PropRuleRow(key="max_loss", label="Max loss", value=max_loss),
        models.PropRuleRow(
            key="daily_loss", label="Max daily loss",
            value="Off" if cfg.daily_loss_limit is None else _usd(cfg.daily_loss_limit),
        ),
        models.PropRuleRow(
            key="consistency", label="Consistency",
            value="Off" if cfg.consistency_max_pct is None else f"Best day at most {cfg.consistency_max_pct * 100:g}% of profit",
        ),
        models.PropRuleRow(
            key="position_cap", label="Position cap",
            value=position_cap_text(cfg.max_open_contracts, cfg.micro_weight),
        ),
    ]


def restriction_rows(rules: models.PropRules) -> List[models.PropRestriction]:
    return [
        models.PropRestriction(
            key="no_news", label="News trading",
            detail=f"No entries within {rules.news_window_minutes} min of a high-impact event" if rules.no_news else "Allowed",
            on=rules.no_news,
        ),
        models.PropRestriction(
            key="no_overnight", label="Holding overnight",
            detail=f"Flat by {rules.close_time} ET every trading day" if rules.no_overnight else "Allowed",
            on=rules.no_overnight,
        ),
        models.PropRestriction(
            key="no_weekend", label="Holding over the weekend",
            detail=f"Flat by {rules.close_time} ET on Fridays" if rules.no_weekend else "Allowed",
            on=rules.no_weekend,
        ),
    ]
