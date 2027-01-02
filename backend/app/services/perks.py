from __future__ import annotations

import calendar
import json
import re
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any

from app.models import (
    CardPerkOut,
    CardPerkProfileOut,
    CardPerkTemplateOut,
    CreateCardPerkProfileRequest,
    CreateCardPerkRequest,
    PerkCadence,
    PerkCyclePeriodOut,
    PerkCycleType,
    PerkMatchedTransactionOut,
    PerkPeriodMode,
    PerksDashboardResponse,
    PerkTemplateItemOut,
    SetPerkUsageRequest,
    UpdateCardPerkProfileRequest,
    UpdateCardPerkRequest,
)

CADENCE_LABELS: dict[str, str] = {
    "monthly": "Monthly",
    "quarterly": "Quarterly",
    "semiannual": "Semi-Annual",
    "annual_calendar": "Annual (Calendar)",
    "annual_anniversary": "Annual (Anniversary)",
    "multi_year": "Every 4 Years",
}

CARD_BILL_PAYMENT_PATTERNS = (
    "payment thank you",
    "payment - thank you",
    "autopay",
    "auto pay",
    "automatic payment",
    "online payment",
    "mobile payment",
    "credit card payment",
    "epayment",
)


@dataclass(frozen=True)
class PeriodWindow:
    period_key: str
    period_label: str
    start_date: date
    end_date: date
    allowance: float


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _safe_date(year: int, month: int, day: int) -> date:
    last_day = calendar.monthrange(year, month)[1]
    return date(year, month, min(max(1, day), last_day))


def _cadence_label(cadence: str, multi_year_interval: int = 4) -> str:
    if cadence == "multi_year":
        return f"Every {multi_year_interval} Years"
    return CADENCE_LABELS.get(cadence, cadence)


def _annualized_perk_value(
    amount: float,
    cadence: str,
    december_bonus_amount: float = 0.0,
    multi_year_interval: int = 4,
) -> float:
    if cadence == "monthly":
        return round(amount * 12.0 + december_bonus_amount, 2)
    if cadence == "quarterly":
        return round(amount * 4.0, 2)
    if cadence == "semiannual":
        return round(amount * 2.0, 2)
    if cadence in ("annual_calendar", "annual_anniversary"):
        return round(amount, 2)
    if cadence == "multi_year":
        return round(amount / max(1, multi_year_interval), 2)
    return round(amount, 2)


# ---------- Built-In 2026 Card Preset Templates ----------

_RAW_CARD_TEMPLATES: list[dict[str, Any]] = [
    {
        "template_id": "amex_platinum",
        "card_name": "Amex Platinum",
        "issuer": "American Express",
        "annual_fee": 895.0,
        "card_color": "#2C2C2E",
        "tagline": "Hotel, Resy, Digital Entertainment, lululemon, CLEAR+, Airline, Uber & Walmart+ credits",
        "perks": [
            {
                "name": "Prepaid Hotel / Lodging Credit",
                "description": "Up to $300 semi-annually on prepaid Fine Hotels + Resorts or The Hotel Collection bookings via Amex Travel",
                "amount": 300.0,
                "cadence": "semiannual",
                "tracking_mode": "hybrid",
                "match_keywords": [
                    "amex hotel",
                    "fine hotels",
                    "hotel collection",
                    "amex travel",
                    "amextravel",
                    "airbnb luxe",
                ],
                "match_sign": "credit",
            },
            {
                "name": "Resy Dining Credit",
                "description": "Up to $100 per quarter at eligible U.S. Resy restaurants (enrollment required)",
                "amount": 100.0,
                "cadence": "quarterly",
                "tracking_mode": "hybrid",
                "match_keywords": ["resy", "amex resy"],
                "match_sign": "credit",
            },
            {
                "name": "Digital Entertainment Credit",
                "description": "Up to $25/month for Disney+, Hulu, ESPN+, NYT, WSJ, Peacock, Paramount+, YouTube Premium/TV",
                "amount": 25.0,
                "cadence": "monthly",
                "tracking_mode": "hybrid",
                "match_keywords": [
                    "digital entertainment",
                    "amex digital",
                    "disney+",
                    "disney plus",
                    "hulu",
                    "espn",
                    "nytimes",
                    "new york times",
                    "wsj",
                    "wall street journal",
                    "peacock",
                    "paramount",
                    "youtube",
                ],
                "match_sign": "credit",
            },
            {
                "name": "lululemon Credit",
                "description": "Up to $75 per quarter at U.S. lululemon stores or lululemon.com (enrollment required)",
                "amount": 75.0,
                "cadence": "quarterly",
                "tracking_mode": "hybrid",
                "match_keywords": ["lululemon"],
                "match_sign": "credit",
            },
            {
                "name": "CLEAR+ Membership Credit",
                "description": "Up to $219 per calendar year toward an auto-renewing CLEAR+ membership",
                "amount": 219.0,
                "cadence": "annual_calendar",
                "tracking_mode": "hybrid",
                "match_keywords": ["clear", "clearme", "clear me"],
                "match_sign": "credit",
            },
            {
                "name": "Airline Fee Credit",
                "description": "Up to $200 per calendar year in incidental fees with your selected airline",
                "amount": 200.0,
                "cadence": "annual_calendar",
                "tracking_mode": "hybrid",
                "match_keywords": [
                    "airline fee",
                    "airline credit",
                    "amex airline",
                    "united",
                    "delta",
                    "american airlines",
                    "southwest",
                    "alaska air",
                    "jetblue",
                ],
                "match_sign": "credit",
            },
            {
                "name": "Uber Cash",
                "description": "$15/month in Uber Cash ($35 in December) loaded directly into your Uber account",
                "amount": 15.0,
                "december_bonus_amount": 20.0,
                "cadence": "monthly",
                "tracking_mode": "manual",
                "match_keywords": [],
                "match_sign": "credit",
            },
            {
                "name": "Uber One Membership Credit",
                "description": "Up to $120 per calendar year for an auto-renewing Uber One membership",
                "amount": 120.0,
                "cadence": "annual_calendar",
                "tracking_mode": "hybrid",
                "match_keywords": ["uber one", "uberone"],
                "match_sign": "credit",
            },
            {
                "name": "Walmart+ Membership Credit",
                "description": "Up to $12.95/month statement credit for a monthly Walmart+ membership",
                "amount": 12.95,
                "cadence": "monthly",
                "tracking_mode": "hybrid",
                "match_keywords": ["walmart+", "walmart plus", "wmt plus", "walmart"],
                "match_sign": "credit",
            },
            {
                "name": "Oura Ring Credit",
                "description": "Up to $200 per calendar year at ouraring.com (enrollment required)",
                "amount": 200.0,
                "cadence": "annual_calendar",
                "tracking_mode": "hybrid",
                "match_keywords": ["oura", "ouraring"],
                "match_sign": "credit",
            },
            {
                "name": "Global Entry / TSA PreCheck Credit",
                "description": "Up to $120 statement credit every 4 years for Global Entry or TSA PreCheck",
                "amount": 120.0,
                "cadence": "multi_year",
                "multi_year_interval": 4,
                "tracking_mode": "hybrid",
                "match_keywords": [
                    "global entry",
                    "tsa precheck",
                    "tsa pre",
                    "cbp trusted traveler",
                ],
                "match_sign": "credit",
            },
        ],
    },
    {
        "template_id": "chase_sapphire_reserve",
        "card_name": "Chase Sapphire Reserve",
        "issuer": "Chase",
        "annual_fee": 795.0,
        "card_color": "#172554",
        "tagline": "$300 billable-yr travel credit, $500 The Edit, $300 dining, $300 StubHub, DoorDash, Lyft, Peloton & Apple",
        "perks": [
            {
                "name": "Annual Travel Credit",
                "description": "Up to $300 per cardmember anniversary (billable) year automatically applied to travel purchases",
                "amount": 300.0,
                "cadence": "annual_anniversary",
                "tracking_mode": "hybrid",
                "match_keywords": [
                    "travel credit",
                    "annual travel credit",
                    "chase travel credit",
                    "sapphire travel credit",
                ],
                "match_sign": "credit",
            },
            {
                "name": "The Edit Hotel Credit",
                "description": "Up to $500 per calendar year ($250 per prepaid 2+ night booking with The Edit by Chase Travel)",
                "amount": 500.0,
                "cadence": "annual_calendar",
                "tracking_mode": "hybrid",
                "match_keywords": [
                    "the edit",
                    "edit hotel",
                    "chase travel",
                    "cl *chase travel",
                ],
                "match_sign": "credit",
            },
            {
                "name": "Exclusive Tables Dining Credit",
                "description": "Up to $150 semi-annually ($300/calendar year) at Sapphire Reserve Exclusive Tables on OpenTable",
                "amount": 150.0,
                "cadence": "semiannual",
                "tracking_mode": "hybrid",
                "match_keywords": [
                    "exclusive tables",
                    "sapphire dining",
                    "dining credit",
                    "opentable",
                ],
                "match_sign": "credit",
            },
            {
                "name": "StubHub / viagogo Credit",
                "description": "Up to $150 semi-annually ($300/calendar year) on eligible StubHub or viagogo purchases",
                "amount": 150.0,
                "cadence": "semiannual",
                "tracking_mode": "hybrid",
                "match_keywords": ["stubhub", "viagogo"],
                "match_sign": "credit",
            },
            {
                "name": "DoorDash Monthly Promos",
                "description": "Up to $35/month ($15 any-order + two $10 non-restaurant promos) with complimentary DashPass",
                "amount": 35.0,
                "cadence": "monthly",
                "tracking_mode": "manual",
                "match_keywords": [],
                "match_sign": "credit",
            },
            {
                "name": "Lyft In-App Credit",
                "description": "Up to $10/month ($120/calendar year) in Lyft ride credits when paying with Sapphire Reserve",
                "amount": 10.0,
                "cadence": "monthly",
                "tracking_mode": "manual",
                "match_keywords": [],
                "match_sign": "credit",
            },
            {
                "name": "Peloton Membership Credit",
                "description": "Up to $10/month ($120/calendar year) statement credit toward eligible Peloton memberships",
                "amount": 10.0,
                "cadence": "monthly",
                "tracking_mode": "hybrid",
                "match_keywords": ["peloton"],
                "match_sign": "credit",
            },
            {
                "name": "Apple TV+ & Apple Music",
                "description": "Complimentary Apple TV+ ($180) and Apple Music ($144) subscriptions ($324/yr value when activated)",
                "amount": 324.0,
                "cadence": "annual_calendar",
                "tracking_mode": "manual",
                "match_keywords": [],
                "match_sign": "credit",
            },
            {
                "name": "Global Entry / TSA PreCheck / NEXUS",
                "description": "Up to $120 statement credit every 4 years for application or renewal fees",
                "amount": 120.0,
                "cadence": "multi_year",
                "multi_year_interval": 4,
                "tracking_mode": "hybrid",
                "match_keywords": [
                    "global entry",
                    "tsa precheck",
                    "tsa pre",
                    "nexus",
                    "cbp trusted traveler",
                ],
                "match_sign": "credit",
            },
        ],
    },
    {
        "template_id": "bilt_obsidian",
        "card_name": "Bilt Obsidian",
        "issuer": "Bilt Rewards",
        "annual_fee": 95.0,
        "card_color": "#18181B",
        "tagline": "$50 semi-annual hotel credit (converts to $100 anniversary Bilt Cash in 2027) & Rent Day perks",
        "perks": [
            {
                "name": "Bilt Travel Hotel Credit",
                "description": "Up to $50 every 6 months ($100/calendar year) on 2+ night Bilt Travel bookings (converts to $100 Anniversary Bilt Cash at your 2027 anniversary)",
                "amount": 50.0,
                "cadence": "semiannual",
                "tracking_mode": "hybrid",
                "match_keywords": ["bilt travel", "bilt hotel"],
                "match_sign": "credit",
            },
            {
                "name": "Monthly Bilt Cash / Rent Day Perk",
                "description": "Track your monthly Rent Day bonus or Bilt Cash redemption (edit value anytime)",
                "amount": 15.0,
                "cadence": "monthly",
                "tracking_mode": "manual",
                "match_keywords": [],
                "match_sign": "credit",
            },
            {
                "name": "Annual Bilt Cash Credit (2027+)",
                "description": "$100 annual Bilt Cash awarded on your card anniversary starting in 2027 (enable from Hidden Perks once active on your card)",
                "amount": 100.0,
                "cadence": "annual_anniversary",
                "tracking_mode": "manual",
                "match_keywords": [],
                "match_sign": "credit",
                "is_active": False,
            },
        ],
    },
    {
        "template_id": "chase_sapphire_preferred",
        "card_name": "Chase Sapphire Preferred",
        "issuer": "Chase",
        "annual_fee": 95.0,
        "card_color": "#0A4DA2",
        "tagline": "$100 Chase Travel hotel credit, monthly DoorDash credit, Apple TV+ & TSA PreCheck",
        "perks": [
            {
                "name": "Chase Travel Hotel Credit",
                "description": "Up to $100 per anniversary year in statement credits on hotel stays booked through Chase Travel",
                "amount": 100.0,
                "cadence": "annual_anniversary",
                "tracking_mode": "hybrid",
                "match_keywords": [
                    "chase travel",
                    "hotel credit",
                    "cl *chase travel",
                    "annual hotel credit",
                ],
                "match_sign": "credit",
            },
            {
                "name": "DoorDash Non-Restaurant Credit",
                "description": "$10 monthly DoorDash promo credit on grocery/retail orders with complimentary DashPass",
                "amount": 10.0,
                "cadence": "monthly",
                "tracking_mode": "manual",
                "match_keywords": [],
                "match_sign": "credit",
            },
            {
                "name": "Apple TV+ Subscription Benefit",
                "description": "Complimentary annual Apple TV+ benefit (mark used once activated)",
                "amount": 130.0,
                "cadence": "annual_calendar",
                "tracking_mode": "manual",
                "match_keywords": [],
                "match_sign": "credit",
            },
            {
                "name": "Global Entry / TSA PreCheck / NEXUS",
                "description": "Up to $120 statement credit every 4 years for application or renewal fees",
                "amount": 120.0,
                "cadence": "multi_year",
                "multi_year_interval": 4,
                "tracking_mode": "hybrid",
                "match_keywords": [
                    "global entry",
                    "tsa precheck",
                    "tsa pre",
                    "nexus",
                    "cbp trusted traveler",
                ],
                "match_sign": "credit",
            },
        ],
    },
    {
        "template_id": "bilt_palladium",
        "card_name": "Bilt Palladium",
        "issuer": "Bilt Rewards",
        "annual_fee": 495.0,
        "card_color": "#48484A",
        "tagline": "Semi-annual $200 Bilt Travel hotel credit & $200 annual Bilt Cash credit",
        "perks": [
            {
                "name": "Bilt Travel Hotel Credit",
                "description": "Up to $200 every 6 months ($400/year) on eligible Bilt Travel Portal hotel stays",
                "amount": 200.0,
                "cadence": "semiannual",
                "tracking_mode": "hybrid",
                "match_keywords": ["bilt travel", "bilt hotel"],
                "match_sign": "credit",
            },
            {
                "name": "Annual Bilt Cash Credit",
                "description": "$200 annual Bilt Cash credit awarded each card anniversary year",
                "amount": 200.0,
                "cadence": "annual_anniversary",
                "tracking_mode": "manual",
                "match_keywords": [],
                "match_sign": "credit",
            },
        ],
    },
    {
        "template_id": "bilt_blue",
        "card_name": "Bilt Blue / Classic",
        "issuer": "Bilt Rewards",
        "annual_fee": 0.0,
        "card_color": "#1D4ED8",
        "tagline": "$0 annual fee — monthly Rent Day bonus & partner perk tracker",
        "perks": [
            {
                "name": "Monthly Rent Day Bonus",
                "description": "1st-of-month double points & transfer bonus reminder (edit value to match your usage)",
                "amount": 15.0,
                "cadence": "monthly",
                "tracking_mode": "manual",
                "match_keywords": [],
                "match_sign": "credit",
            },
        ],
    },
    {
        "template_id": "custom",
        "card_name": "Custom Credit Card",
        "issuer": "",
        "annual_fee": 0.0,
        "card_color": "#3A3A3C",
        "tagline": "Start blank and add your own custom statement credits & recurring perks",
        "perks": [],
    },
]

CARD_TEMPLATES_BY_ID: dict[str, dict[str, Any]] = {
    t["template_id"]: t for t in _RAW_CARD_TEMPLATES
}


def list_card_templates() -> list[CardPerkTemplateOut]:
    results: list[CardPerkTemplateOut] = []
    for tpl in _RAW_CARD_TEMPLATES:
        perks_out: list[PerkTemplateItemOut] = []
        annual_total = 0.0
        for p in tpl["perks"]:
            dec_bonus = float(p.get("december_bonus_amount", 0.0))
            interval = int(p.get("multi_year_interval", 4))
            ann_val = _annualized_perk_value(
                float(p["amount"]), str(p["cadence"]), dec_bonus, interval
            )
            if p.get("is_active", True):
                annual_total += ann_val
            perks_out.append(
                PerkTemplateItemOut(
                    name=p["name"],
                    description=p.get("description", ""),
                    amount=round(float(p["amount"]), 2),
                    december_bonus_amount=round(dec_bonus, 2),
                    cadence=p["cadence"],
                    cadence_label=_cadence_label(p["cadence"], interval),
                    multi_year_interval=interval,
                    tracking_mode=p.get("tracking_mode", "hybrid"),
                    match_keywords=list(p.get("match_keywords", [])),
                    match_sign=p.get("match_sign", "credit"),
                    annual_value=ann_val,
                )
            )
        results.append(
            CardPerkTemplateOut(
                template_id=tpl["template_id"],
                card_name=tpl["card_name"],
                issuer=tpl["issuer"],
                annual_fee=round(float(tpl["annual_fee"]), 2),
                card_color=tpl["card_color"],
                tagline=tpl["tagline"],
                total_annual_perk_value=round(annual_total, 2),
                perks=perks_out,
            )
        )
    return results


# ---------- Period Resolution & Auto-Matching ----------

def resolve_current_period(
    cadence: str,
    today: date,
    amount: float,
    december_bonus_amount: float = 0.0,
    renewal_month: int = 1,
    renewal_day: int = 1,
    multi_year_interval: int = 4,
) -> PeriodWindow:
    y, m = today.year, today.month
    if cadence == "monthly":
        start = date(y, m, 1)
        end = date(y, m, calendar.monthrange(y, m)[1])
        allowance = round(amount + (december_bonus_amount if m == 12 else 0.0), 2)
        return PeriodWindow(
            period_key=f"{y:04d}-{m:02d}",
            period_label=start.strftime("%b %Y"),
            start_date=start,
            end_date=end,
            allowance=allowance,
        )

    if cadence == "quarterly":
        q = (m - 1) // 3 + 1
        start_m = (q - 1) * 3 + 1
        end_m = start_m + 2
        start = date(y, start_m, 1)
        end = date(y, end_m, calendar.monthrange(y, end_m)[1])
        return PeriodWindow(
            period_key=f"{y:04d}-Q{q}",
            period_label=f"Q{q} {y}",
            start_date=start,
            end_date=end,
            allowance=round(amount, 2),
        )

    if cadence == "semiannual":
        h = 1 if m <= 6 else 2
        start = date(y, 1, 1) if h == 1 else date(y, 7, 1)
        end = date(y, 6, 30) if h == 1 else date(y, 12, 31)
        label = f"Jan–Jun {y}" if h == 1 else f"Jul–Dec {y}"
        return PeriodWindow(
            period_key=f"{y:04d}-H{h}",
            period_label=label,
            start_date=start,
            end_date=end,
            allowance=round(amount, 2),
        )

    if cadence == "annual_anniversary":
        this_year_anniv = _safe_date(y, renewal_month, renewal_day)
        if today >= this_year_anniv:
            start = this_year_anniv
            next_anniv = _safe_date(y + 1, renewal_month, renewal_day)
        else:
            start = _safe_date(y - 1, renewal_month, renewal_day)
            next_anniv = this_year_anniv
        end = next_anniv - timedelta(days=1)
        return PeriodWindow(
            period_key=f"anniv:{start.isoformat()}",
            period_label=f"{start.strftime('%b %Y')}–{end.strftime('%b %Y')}",
            start_date=start,
            end_date=end,
            allowance=round(amount, 2),
        )

    if cadence == "multi_year":
        interval = max(2, multi_year_interval)
        start = _safe_date(y - interval + 1, 1, 1)
        end = date(y, 12, 31)
        return PeriodWindow(
            period_key=f"multi{interval}",
            period_label=f"{start.year}–{end.year} ({interval}-yr window)",
            start_date=start,
            end_date=end,
            allowance=round(amount, 2),
        )

    # Default: annual_calendar
    start = date(y, 1, 1)
    end = date(y, 12, 31)
    return PeriodWindow(
        period_key=f"{y:04d}",
        period_label=f"{y}",
        start_date=start,
        end_date=end,
        allowance=round(amount, 2),
    )


def list_ytd_periods(
    cadence: str,
    today: date,
    amount: float,
    december_bonus_amount: float = 0.0,
    renewal_month: int = 1,
    renewal_day: int = 1,
    multi_year_interval: int = 4,
) -> list[PeriodWindow]:
    """Return all reset windows elapsed so far in the current year (for honest YTD ROI)."""
    y, m = today.year, today.month
    if cadence == "monthly":
        windows: list[PeriodWindow] = []
        for month_idx in range(1, m + 1):
            start = date(y, month_idx, 1)
            end = date(y, month_idx, calendar.monthrange(y, month_idx)[1])
            allowance = round(amount + (december_bonus_amount if month_idx == 12 else 0.0), 2)
            windows.append(
                PeriodWindow(
                    period_key=f"{y:04d}-{month_idx:02d}",
                    period_label=start.strftime("%b %Y"),
                    start_date=start,
                    end_date=end,
                    allowance=allowance,
                )
            )
        return windows

    if cadence == "quarterly":
        current_q = (m - 1) // 3 + 1
        windows = []
        for q in range(1, current_q + 1):
            sm = (q - 1) * 3 + 1
            em = sm + 2
            windows.append(
                PeriodWindow(
                    period_key=f"{y:04d}-Q{q}",
                    period_label=f"Q{q} {y}",
                    start_date=date(y, sm, 1),
                    end_date=date(y, em, calendar.monthrange(y, em)[1]),
                    allowance=round(amount, 2),
                )
            )
        return windows

    if cadence == "semiannual":
        current_h = 1 if m <= 6 else 2
        windows = [
            PeriodWindow(
                period_key=f"{y:04d}-H1",
                period_label=f"Jan–Jun {y}",
                start_date=date(y, 1, 1),
                end_date=date(y, 6, 30),
                allowance=round(amount, 2),
            )
        ]
        if current_h == 2:
            windows.append(
                PeriodWindow(
                    period_key=f"{y:04d}-H2",
                    period_label=f"Jul–Dec {y}",
                    start_date=date(y, 7, 1),
                    end_date=date(y, 12, 31),
                    allowance=round(amount, 2),
                )
            )
        return windows

    # annual_calendar, annual_anniversary, multi_year -> single current window
    return [
        resolve_current_period(
            cadence,
            today,
            amount,
            december_bonus_amount,
            renewal_month,
            renewal_day,
            multi_year_interval,
        )
    ]


_MONTH_INITIALS = ["J", "F", "M", "A", "M", "J", "J", "A", "S", "O", "N", "D"]


def list_full_cycle_periods(
    cadence: str,
    today: date,
    amount: float,
    december_bonus_amount: float = 0.0,
    renewal_month: int = 1,
    renewal_day: int = 1,
    multi_year_interval: int = 4,
) -> list[tuple[PeriodWindow, str, bool]]:
    """Return every window in the perk's full cycle as (window, short_label, is_future)."""
    y, m = today.year, today.month
    if cadence == "monthly":
        out: list[tuple[PeriodWindow, str, bool]] = []
        for month_idx in range(1, 13):
            start = date(y, month_idx, 1)
            end = date(y, month_idx, calendar.monthrange(y, month_idx)[1])
            allowance = round(amount + (december_bonus_amount if month_idx == 12 else 0.0), 2)
            out.append(
                (
                    PeriodWindow(
                        period_key=f"{y:04d}-{month_idx:02d}",
                        period_label=start.strftime("%b %Y"),
                        start_date=start,
                        end_date=end,
                        allowance=allowance,
                    ),
                    _MONTH_INITIALS[month_idx - 1],
                    month_idx > m,
                )
            )
        return out

    if cadence == "quarterly":
        current_q = (m - 1) // 3 + 1
        out = []
        for q in range(1, 5):
            sm = (q - 1) * 3 + 1
            em = sm + 2
            out.append(
                (
                    PeriodWindow(
                        period_key=f"{y:04d}-Q{q}",
                        period_label=f"Q{q} {y}",
                        start_date=date(y, sm, 1),
                        end_date=date(y, em, calendar.monthrange(y, em)[1]),
                        allowance=round(amount, 2),
                    ),
                    f"Q{q}",
                    q > current_q,
                )
            )
        return out

    if cadence == "semiannual":
        current_h = 1 if m <= 6 else 2
        return [
            (
                PeriodWindow(
                    period_key=f"{y:04d}-H1",
                    period_label=f"Jan–Jun {y}",
                    start_date=date(y, 1, 1),
                    end_date=date(y, 6, 30),
                    allowance=round(amount, 2),
                ),
                "H1",
                False,
            ),
            (
                PeriodWindow(
                    period_key=f"{y:04d}-H2",
                    period_label=f"Jul–Dec {y}",
                    start_date=date(y, 7, 1),
                    end_date=date(y, 12, 31),
                    allowance=round(amount, 2),
                ),
                "H2",
                current_h < 2,
            ),
        ]

    cur = resolve_current_period(
        cadence=cadence,
        today=today,
        amount=amount,
        december_bonus_amount=december_bonus_amount,
        renewal_month=renewal_month,
        renewal_day=renewal_day,
        multi_year_interval=multi_year_interval,
    )
    if cadence == "annual_anniversary":
        short_lbl = "Billable Yr"
    elif cadence == "multi_year":
        short_lbl = f"{max(2, multi_year_interval)}-Yr"
    else:
        short_lbl = str(y)
    return [(cur, short_lbl, False)]


_MONTH_ABBR = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def _format_range_label(start: date, end: date) -> str:
    if start == end:
        return f"{_MONTH_ABBR[start.month - 1]} {start.day}, {start.year}"
    if start.year == end.year:
        return f"{_MONTH_ABBR[start.month - 1]} {start.day} – {_MONTH_ABBR[end.month - 1]} {end.day}, {end.year}"
    return (
        f"{_MONTH_ABBR[start.month - 1]} {start.day}, {start.year} – "
        f"{_MONTH_ABBR[end.month - 1]} {end.day}, {end.year}"
    )


def _resolve_perks_date_scope(
    today: date,
    year: int | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
) -> tuple[PerkPeriodMode, date, date, bool]:
    """Return (period_mode, range_start, range_end, is_historical)."""
    if start_date is not None or end_date is not None:
        r_start = start_date or date(end_date.year, 1, 1)  # type: ignore[union-attr]
        r_end = end_date or max(today, r_start)
        if r_start > r_end:
            raise ValueError("start_date must be on or before end_date.")
        if (r_end.year - r_start.year) > 10:
            raise ValueError("Custom perks date range cannot exceed 10 years.")
        return "custom", r_start, r_end, r_end < today

    if year is not None and year != today.year:
        if year < 2000 or year > 2100:
            raise ValueError("year must be between 2000 and 2100.")
        r_start = date(year, 1, 1)
        r_end = date(year, 12, 31)
        return "year", r_start, r_end, r_end < today

    return "ytd", date(today.year, 1, 1), today, False


def _list_year_periods(
    cadence: str,
    target_year: int,
    today: date,
    amount: float,
    december_bonus_amount: float = 0.0,
    renewal_month: int = 1,
    renewal_day: int = 1,
    multi_year_interval: int = 4,
) -> list[tuple[PeriodWindow, str, bool]]:
    """Return all cycle windows for a specific calendar year (or billable year starting in target_year)."""
    y = target_year
    if cadence == "monthly":
        out: list[tuple[PeriodWindow, str, bool]] = []
        for month_idx in range(1, 13):
            start = date(y, month_idx, 1)
            end = date(y, month_idx, calendar.monthrange(y, month_idx)[1])
            allowance = round(amount + (december_bonus_amount if month_idx == 12 else 0.0), 2)
            out.append(
                (
                    PeriodWindow(
                        period_key=f"{y:04d}-{month_idx:02d}",
                        period_label=start.strftime("%b %Y"),
                        start_date=start,
                        end_date=end,
                        allowance=allowance,
                    ),
                    _MONTH_INITIALS[month_idx - 1],
                    start > today,
                )
            )
        return out

    if cadence == "quarterly":
        out = []
        for q in range(1, 5):
            sm = (q - 1) * 3 + 1
            em = sm + 2
            start = date(y, sm, 1)
            end = date(y, em, calendar.monthrange(y, em)[1])
            out.append(
                (
                    PeriodWindow(
                        period_key=f"{y:04d}-Q{q}",
                        period_label=f"Q{q} {y}",
                        start_date=start,
                        end_date=end,
                        allowance=round(amount, 2),
                    ),
                    f"Q{q}",
                    start > today,
                )
            )
        return out

    if cadence == "semiannual":
        h1_start = date(y, 1, 1)
        h2_start = date(y, 7, 1)
        return [
            (
                PeriodWindow(
                    period_key=f"{y:04d}-H1",
                    period_label=f"Jan–Jun {y}",
                    start_date=h1_start,
                    end_date=date(y, 6, 30),
                    allowance=round(amount, 2),
                ),
                "H1",
                h1_start > today,
            ),
            (
                PeriodWindow(
                    period_key=f"{y:04d}-H2",
                    period_label=f"Jul–Dec {y}",
                    start_date=h2_start,
                    end_date=date(y, 12, 31),
                    allowance=round(amount, 2),
                ),
                "H2",
                h2_start > today,
            ),
        ]

    if cadence == "annual_anniversary":
        anniv_start = _safe_date(y, renewal_month, renewal_day)
        next_anniv = _safe_date(y + 1, renewal_month, renewal_day)
        anniv_end = next_anniv - timedelta(days=1)
        return [
            (
                PeriodWindow(
                    period_key=f"anniv:{anniv_start.isoformat()}",
                    period_label=f"{anniv_start.strftime('%b %Y')}–{anniv_end.strftime('%b %Y')}",
                    start_date=anniv_start,
                    end_date=anniv_end,
                    allowance=round(amount, 2),
                ),
                "Billable Yr",
                anniv_start > today,
            )
        ]

    if cadence == "multi_year":
        interval = max(2, multi_year_interval)
        start = _safe_date(y - interval + 1, 1, 1)
        end = date(y, 12, 31)
        return [
            (
                PeriodWindow(
                    period_key=f"multi{interval}",
                    period_label=f"{start.year}–{end.year} ({interval}-yr window)",
                    start_date=start,
                    end_date=end,
                    allowance=round(amount, 2),
                ),
                f"{interval}-Yr",
                date(y, 1, 1) > today,
            )
        ]

    # annual_calendar
    start = date(y, 1, 1)
    end = date(y, 12, 31)
    return [
        (
            PeriodWindow(
                period_key=f"{y:04d}",
                period_label=f"{y}",
                start_date=start,
                end_date=end,
                allowance=round(amount, 2),
            ),
            str(y),
            start > today,
        )
    ]


def list_range_periods(
    cadence: str,
    range_start: date,
    range_end: date,
    today: date,
    amount: float,
    december_bonus_amount: float = 0.0,
    renewal_month: int = 1,
    renewal_day: int = 1,
    multi_year_interval: int = 4,
) -> list[tuple[PeriodWindow, str, bool]]:
    """Return every perk reset window overlapping [range_start, range_end]."""
    multi_year_span = range_start.year != range_end.year

    if cadence == "monthly":
        ym_list: list[tuple[int, int]] = []
        cy, cm = range_start.year, range_start.month
        while (cy, cm) <= (range_end.year, range_end.month):
            ym_list.append((cy, cm))
            if cm == 12:
                cy += 1
                cm = 1
            else:
                cm += 1
        use_abbrev = len(ym_list) <= 4
        out: list[tuple[PeriodWindow, str, bool]] = []
        for y, m in ym_list:
            start = date(y, m, 1)
            end = date(y, m, calendar.monthrange(y, m)[1])
            allowance = round(amount + (december_bonus_amount if m == 12 else 0.0), 2)
            if use_abbrev:
                short_lbl = f"{_MONTH_ABBR[m - 1]} '{y % 100:02d}" if multi_year_span else _MONTH_ABBR[m - 1]
            else:
                short_lbl = _MONTH_INITIALS[m - 1]
            out.append(
                (
                    PeriodWindow(
                        period_key=f"{y:04d}-{m:02d}",
                        period_label=start.strftime("%b %Y"),
                        start_date=start,
                        end_date=end,
                        allowance=allowance,
                    ),
                    short_lbl,
                    start > today,
                )
            )
        return out

    if cadence == "quarterly":
        out = []
        for y in range(range_start.year, range_end.year + 1):
            for q in range(1, 5):
                sm = (q - 1) * 3 + 1
                em = sm + 2
                start = date(y, sm, 1)
                end = date(y, em, calendar.monthrange(y, em)[1])
                if start <= range_end and end >= range_start:
                    short_lbl = f"Q{q} '{y % 100:02d}" if multi_year_span else f"Q{q}"
                    out.append(
                        (
                            PeriodWindow(
                                period_key=f"{y:04d}-Q{q}",
                                period_label=f"Q{q} {y}",
                                start_date=start,
                                end_date=end,
                                allowance=round(amount, 2),
                            ),
                            short_lbl,
                            start > today,
                        )
                    )
        return out

    if cadence == "semiannual":
        out = []
        for y in range(range_start.year, range_end.year + 1):
            halves = [
                (1, date(y, 1, 1), date(y, 6, 30), f"Jan–Jun {y}"),
                (2, date(y, 7, 1), date(y, 12, 31), f"Jul–Dec {y}"),
            ]
            for h, start, end, label in halves:
                if start <= range_end and end >= range_start:
                    short_lbl = f"H{h} '{y % 100:02d}" if multi_year_span else f"H{h}"
                    out.append(
                        (
                            PeriodWindow(
                                period_key=f"{y:04d}-H{h}",
                                period_label=label,
                                start_date=start,
                                end_date=end,
                                allowance=round(amount, 2),
                            ),
                            short_lbl,
                            start > today,
                        )
                    )
        return out

    if cadence == "annual_anniversary":
        raw_windows: list[PeriodWindow] = []
        for y in range(range_start.year - 1, range_end.year + 1):
            anniv_start = _safe_date(y, renewal_month, renewal_day)
            anniv_end = _safe_date(y + 1, renewal_month, renewal_day) - timedelta(days=1)
            if anniv_start <= range_end and anniv_end >= range_start:
                raw_windows.append(
                    PeriodWindow(
                        period_key=f"anniv:{anniv_start.isoformat()}",
                        period_label=f"{anniv_start.strftime('%b %Y')}–{anniv_end.strftime('%b %Y')}",
                        start_date=anniv_start,
                        end_date=anniv_end,
                        allowance=round(amount, 2),
                    )
                )
        out = []
        for win in raw_windows:
            short_lbl = (
                "Billable Yr"
                if len(raw_windows) == 1
                else f"{win.start_date.strftime('%b %y')}–{win.end_date.strftime('%b %y')}"
            )
            out.append((win, short_lbl, win.start_date > today))
        return out

    if cadence == "multi_year":
        interval = max(2, multi_year_interval)
        start = _safe_date(range_end.year - interval + 1, 1, 1)
        end = date(range_end.year, 12, 31)
        return [
            (
                PeriodWindow(
                    period_key=f"multi{interval}",
                    period_label=f"{start.year}–{end.year} ({interval}-yr window)",
                    start_date=start,
                    end_date=end,
                    allowance=round(amount, 2),
                ),
                f"{interval}-Yr",
                range_start > today,
            )
        ]

    # annual_calendar
    out = []
    for y in range(range_start.year, range_end.year + 1):
        start = date(y, 1, 1)
        end = date(y, 12, 31)
        out.append(
            (
                PeriodWindow(
                    period_key=f"{y:04d}",
                    period_label=f"{y}",
                    start_date=start,
                    end_date=end,
                    allowance=round(amount, 2),
                ),
                str(y),
                start > today,
            )
        )
    return out


def _override_applies_to_scope(
    cadence: str,
    override_row: sqlite3.Row | None,
    period_mode: PerkPeriodMode,
    range_start: date,
    range_end: date,
    today: date,
) -> sqlite3.Row | None:
    if override_row is None or cadence != "multi_year" or period_mode == "ytd":
        return override_row
    if range_start <= today <= range_end:
        return override_row
    updated_iso = str(override_row["updated_at"] or "")[:10]
    if range_start.isoformat() <= updated_iso <= range_end.isoformat():
        return override_row
    return None


def _compute_available_years(
    conn: sqlite3.Connection,
    user_id: str,
    linked_acc_ids: list[str],
    override_rows: list[sqlite3.Row],
    today: date,
) -> list[int]:
    years: set[int] = {
        yr for yr in (today.year - 1, today.year - 2, today.year - 3) if yr >= 2000
    }
    if linked_acc_ids:
        placeholders = ",".join("?" for _ in linked_acc_ids)
        yr_rows = conn.execute(
            f"""
            SELECT DISTINCT CAST(substr(date, 1, 4) AS INTEGER) AS yr
            FROM transactions
            WHERE user_id = ?
              AND account_id IN ({placeholders})
            """,
            [user_id, *linked_acc_ids],
        ).fetchall()
        for row in yr_rows:
            yr = int(row["yr"] or 0)
            if 2000 <= yr < today.year:
                years.add(yr)
    for ov in override_rows:
        m = re.search(r"(\d{4})", str(ov["period_key"] or ""))
        if m:
            yr = int(m.group(1))
            if 2000 <= yr < today.year:
                years.add(yr)
    return sorted(years, reverse=True)


def _resolve_cycle_metadata(
    cadence: str,
    today: date,
    current_win: PeriodWindow,
    multi_year_interval: int = 4,
) -> tuple[PerkCycleType, str]:
    if cadence == "annual_anniversary":
        return "anniversary", f"Billable Yr ({current_win.period_label})"
    if cadence == "multi_year":
        interval = max(2, multi_year_interval)
        return "multi_year", f"Rolling {interval}-Yr ({current_win.start_date.year}–{current_win.end_date.year})"
    return "calendar", f"{today.year} Calendar Yr"


def _build_card_cycle_summary(perks: list[CardPerkOut]) -> str:
    active = [p for p in perks if p.is_active]
    has_cal = any(p.cycle_type == "calendar" for p in active)
    has_anniv = any(p.cycle_type == "anniversary" for p in active)
    if has_cal and has_anniv:
        return "Mixed: Billable + Calendar Yr"
    if has_anniv:
        return "Billable (Anniversary) Year"
    if has_cal:
        return "Calendar Year (Jan–Dec)"
    return "Custom Cycle"


def _parse_keywords(raw: str | None) -> list[str]:
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, list):
            return [str(k).strip().lower() for k in parsed if str(k).strip()]
    except Exception:
        pass
    return []


def _keyword_matches(keyword: str, haystack: str) -> bool:
    kw = keyword.strip().lower()
    if not kw:
        return False
    # For short alphabetic terms (e.g. "clear", "resy", "oura"), use word boundaries
    # so "clear" matches "CLEAR ME" / "AMEX CLEAR CREDIT" without matching "clearance".
    if len(kw) <= 5 and kw.isalpha():
        return re.search(rf"\b{re.escape(kw)}\b", haystack) is not None
    return kw in haystack


def _is_card_bill_payment(tx: sqlite3.Row) -> bool:
    match_type = str(tx["transfer_match_type"] or "")
    if match_type == "cross_account":
        return True
    if bool(tx["is_transfer"]) and match_type not in ("same_card_offset", "same_account_offset"):
        return True
    haystack = f"{tx['merchant_name']} {tx['raw_description']}".lower()
    return any(pat in haystack for pat in CARD_BILL_PAYMENT_PATTERNS)


def _match_transactions_for_window(
    card_txs: list[sqlite3.Row],
    window: PeriodWindow,
    keywords: list[str],
    match_sign: str,
    clip_start: date | None = None,
    clip_end: date | None = None,
) -> tuple[float, list[PerkMatchedTransactionOut]]:
    if not keywords or not card_txs:
        return 0.0, []

    eff_start = max(window.start_date, clip_start) if clip_start is not None else window.start_date
    eff_end = min(window.end_date, clip_end) if clip_end is not None else window.end_date
    if eff_start > eff_end:
        return 0.0, []

    start_iso = eff_start.isoformat()
    end_iso = eff_end.isoformat()
    matched: list[PerkMatchedTransactionOut] = []
    raw_total = 0.0

    for tx in card_txs:
        tx_date = str(tx["date"])
        if tx_date < start_iso or tx_date > end_iso:
            continue
        if _is_card_bill_payment(tx):
            continue

        amt = round(float(tx["amount"]), 2)
        if match_sign == "credit" and amt >= 0:
            continue
        if match_sign == "charge" and amt <= 0:
            continue
        if amt == 0:
            continue

        haystack = f"{tx['merchant_name']} {tx['raw_description']}".lower()
        if not any(_keyword_matches(kw, haystack) for kw in keywords):
            continue

        credited = round(abs(amt), 2)
        raw_total += credited
        matched.append(
            PerkMatchedTransactionOut(
                id=str(tx["id"]),
                date=tx_date,
                merchant_name=str(tx["merchant_name"]),
                amount=amt,
                credited_value=credited,
                is_paired_offset=str(tx["transfer_match_type"] or "") == "same_card_offset",
            )
        )

    matched.sort(key=lambda m: (m.date, m.id), reverse=True)
    return round(raw_total, 2), matched


def _resolve_window_usage(
    window: PeriodWindow,
    auto_amount: float,
    override_row: sqlite3.Row | None,
) -> tuple[float, str, float | None, bool, str]:
    """Return (used_amount, source, manual_amount, is_marked_used, note)."""
    if override_row is not None:
        is_marked = bool(override_row["is_marked_used"])
        raw_manual = override_row["manual_amount"]
        manual_val = round(float(raw_manual), 2) if raw_manual is not None else None
        note = str(override_row["note"] or "")
        if manual_val is not None:
            used = round(min(window.allowance, max(0.0, manual_val)), 2)
        elif is_marked:
            used = round(window.allowance, 2)
        else:
            used = 0.0
        return used, "manual", manual_val, is_marked, note

    if auto_amount > 0:
        return round(min(window.allowance, auto_amount), 2), "auto", None, False, ""

    return 0.0, "none", None, False, ""


def _is_expiring_soon(cadence: str, days_remaining: int, remaining_amount: float, is_active: bool) -> bool:
    if not is_active or remaining_amount <= 0.01:
        return False
    if cadence == "multi_year":
        return False
    threshold = 15 if cadence == "monthly" else 30
    return 0 <= days_remaining <= threshold


# ---------- Dashboard Computation ----------

def build_perks_dashboard(
    conn: sqlite3.Connection,
    user_id: str,
    as_of: date | None = None,
    year: int | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
) -> PerksDashboardResponse:
    today = as_of or date.today()
    period_mode, range_start, range_end, is_historical = _resolve_perks_date_scope(
        today,
        year=year,
        start_date=start_date,
        end_date=end_date,
    )

    profile_rows = conn.execute(
        """
        SELECT
            p.*,
            a.name AS account_name,
            a.mask AS account_mask,
            i.name AS institution_name
        FROM card_perk_profiles p
        LEFT JOIN accounts a ON a.id = p.account_id AND a.user_id = p.user_id
        LEFT JOIN institutions i ON i.id = a.institution_id
        WHERE p.user_id = ?
        ORDER BY p.created_at ASC, p.id ASC
        """,
        (user_id,),
    ).fetchall()

    perk_rows = conn.execute(
        """
        SELECT *
        FROM card_perks
        WHERE user_id = ?
        ORDER BY sort_order ASC, created_at ASC, id ASC
        """,
        (user_id,),
    ).fetchall()

    override_rows = conn.execute(
        """
        SELECT *
        FROM perk_usage_overrides
        WHERE user_id = ?
        """,
        (user_id,),
    ).fetchall()

    perks_by_profile: dict[str, list[sqlite3.Row]] = {}
    for pr in perk_rows:
        perks_by_profile.setdefault(str(pr["profile_id"]), []).append(pr)

    overrides_by_key: dict[tuple[str, str], sqlite3.Row] = {
        (str(ov["perk_id"]), str(ov["period_key"])): ov for ov in override_rows
    }

    # Fetch transactions only for linked account IDs referenced by enrolled cards.
    linked_acc_ids = sorted(
        {str(r["account_id"]) for r in profile_rows if r["account_id"]}
    )
    available_years = _compute_available_years(
        conn, user_id, linked_acc_ids, override_rows, today
    )

    txs_by_account: dict[str, list[sqlite3.Row]] = {}
    if linked_acc_ids:
        placeholders = ",".join("?" for _ in linked_acc_ids)
        # Look back up to 5 years before the earliest active date to support multi-year credits.
        earliest_year = max(1990, min(today.year, range_start.year) - 5)
        earliest_iso = _safe_date(earliest_year, 1, 1).isoformat()
        tx_rows = conn.execute(
            f"""
            SELECT
                id, account_id, date, merchant_name, raw_description,
                amount, is_transfer, transfer_match_type
            FROM transactions
            WHERE user_id = ?
              AND account_id IN ({placeholders})
              AND date >= ?
            ORDER BY date DESC, id DESC
            """,
            [user_id, *linked_acc_ids, earliest_iso],
        ).fetchall()
        for tx in tx_rows:
            txs_by_account.setdefault(str(tx["account_id"]), []).append(tx)

    cards_out: list[CardPerkProfileOut] = []
    expiring_perks_all: list[CardPerkOut] = []
    total_annual_fees = 0.0
    total_ytd_redeemed = 0.0
    total_annual_potential = 0.0
    total_period_potential = 0.0
    total_available_now = 0.0

    for prof in profile_rows:
        prof_id = str(prof["id"])
        acc_id = str(prof["account_id"]) if prof["account_id"] else None
        card_txs = txs_by_account.get(acc_id, []) if acc_id else []
        ren_month = int(prof["renewal_month"])
        ren_day = int(prof["renewal_day"])
        card_fee = round(float(prof["annual_fee"]), 2)

        card_perks_out: list[CardPerkOut] = []
        card_ytd_redeemed = 0.0
        card_annual_potential = 0.0
        card_period_potential = 0.0
        card_available_now = 0.0
        card_active_count = 0
        card_used_count = 0
        card_expiring_count = 0

        for pr in perks_by_profile.get(prof_id, []):
            perk_id = str(pr["id"])
            cadence = str(pr["cadence"])
            amount = round(float(pr["amount"]), 2)
            dec_bonus = round(float(pr["december_bonus_amount"] or 0.0), 2)
            interval = int(pr["multi_year_interval"] or 4)
            tracking_mode = str(pr["tracking_mode"] or "hybrid")
            match_sign = str(pr["match_sign"] or "credit")
            keywords = _parse_keywords(pr["match_keywords"])
            is_active = bool(pr["is_active"])
            perk_annual_pot = _annualized_perk_value(amount, cadence, dec_bonus, interval)

            if period_mode == "ytd":
                current_win = resolve_current_period(
                    cadence=cadence,
                    today=today,
                    amount=amount,
                    december_bonus_amount=dec_bonus,
                    renewal_month=ren_month,
                    renewal_day=ren_day,
                    multi_year_interval=interval,
                )

                # Match transactions for the current window
                if tracking_mode == "hybrid" and acc_id and keywords:
                    auto_amt, matched_txs = _match_transactions_for_window(
                        card_txs, current_win, keywords, match_sign
                    )
                else:
                    auto_amt, matched_txs = 0.0, []

                cur_override = overrides_by_key.get((perk_id, current_win.period_key))
                used_amt, source, manual_val, is_marked, manual_note = _resolve_window_usage(
                    current_win, auto_amt, cur_override
                )
                remaining_amt = round(max(0.0, current_win.allowance - used_amt), 2)
                usage_pct = (
                    round(min(100.0, (used_amt / current_win.allowance) * 100.0), 1)
                    if current_win.allowance > 0
                    else 0.0
                )
                if remaining_amt <= 0.01:
                    status = "used"
                elif used_amt > 0.0:
                    status = "partial"
                else:
                    status = "available"

                days_rem = max(0, (current_win.end_date - today).days)
                expiring = _is_expiring_soon(cadence, days_rem, remaining_amt, is_active)
                avail_for_card = remaining_amt

                # Compute full-cycle period breakdown and honest YTD redeemed in a single pass
                full_cycle = list_full_cycle_periods(
                    cadence=cadence,
                    today=today,
                    amount=amount,
                    december_bonus_amount=dec_bonus,
                    renewal_month=ren_month,
                    renewal_day=ren_day,
                    multi_year_interval=interval,
                )
                cycle_type, cycle_label = _resolve_cycle_metadata(
                    cadence=cadence,
                    today=today,
                    current_win=current_win,
                    multi_year_interval=interval,
                )
                perk_ytd_redeemed = 0.0
                cycle_used_total = 0.0
                cycle_allowance_total = 0.0
                cycle_periods_out: list[PerkCyclePeriodOut] = []

                for win, short_lbl, is_future in full_cycle:
                    cycle_allowance_total += win.allowance
                    is_cur = win.period_key == current_win.period_key

                    if is_future:
                        cycle_periods_out.append(
                            PerkCyclePeriodOut(
                                period_key=win.period_key,
                                short_label=short_lbl,
                                period_label=win.period_label,
                                allowance=win.allowance,
                                used_amount=0.0,
                                status="future",
                                is_current=False,
                                is_future=True,
                            )
                        )
                        continue

                    if is_cur:
                        win_used = used_amt
                        ytd_win_used = used_amt
                        # For multi_year perks, only count toward this year's ROI if redeemed this calendar year or marked manually.
                        if cadence == "multi_year" and source == "auto":
                            this_year_prefix = f"{today.year:04d}-"
                            ytd_only = sum(
                                m.credited_value for m in matched_txs if m.date.startswith(this_year_prefix)
                            )
                            ytd_win_used = round(min(win.allowance, ytd_only), 2)
                        seg_status = status
                    else:
                        if tracking_mode == "hybrid" and acc_id and keywords:
                            w_auto, _ = _match_transactions_for_window(
                                card_txs, win, keywords, match_sign
                            )
                        else:
                            w_auto = 0.0
                        w_ov = overrides_by_key.get((perk_id, win.period_key))
                        win_used, _, _, _, _ = _resolve_window_usage(win, w_auto, w_ov)
                        ytd_win_used = win_used
                        if (win.allowance - win_used) <= 0.01:
                            seg_status = "used"
                        elif win_used > 0.0:
                            seg_status = "partial"
                        else:
                            seg_status = "missed"

                    perk_ytd_redeemed += ytd_win_used
                    cycle_used_total += win_used
                    cycle_periods_out.append(
                        PerkCyclePeriodOut(
                            period_key=win.period_key,
                            short_label=short_lbl,
                            period_label=win.period_label,
                            allowance=win.allowance,
                            used_amount=round(win_used, 2),
                            status=seg_status,  # type: ignore[arg-type]
                            is_current=is_cur,
                            is_future=False,
                        )
                    )

                perk_ytd_redeemed = round(perk_ytd_redeemed, 2)
                cycle_used_total = round(cycle_used_total, 2)
                cycle_allowance_total = round(cycle_allowance_total, 2)
                cycle_pct = (
                    round(min(100.0, (cycle_used_total / cycle_allowance_total) * 100.0), 1)
                    if cycle_allowance_total > 0
                    else 0.0
                )
                perk_period_pot = perk_annual_pot
            else:
                if period_mode == "year":
                    full_cycle = _list_year_periods(
                        cadence=cadence,
                        target_year=range_start.year,
                        today=today,
                        amount=amount,
                        december_bonus_amount=dec_bonus,
                        renewal_month=ren_month,
                        renewal_day=ren_day,
                        multi_year_interval=interval,
                    )
                    clip_start: date | None = None
                    clip_end: date | None = today
                else:
                    full_cycle = list_range_periods(
                        cadence=cadence,
                        range_start=range_start,
                        range_end=range_end,
                        today=today,
                        amount=amount,
                        december_bonus_amount=dec_bonus,
                        renewal_month=ren_month,
                        renewal_day=ren_day,
                        multi_year_interval=interval,
                    )
                    clip_start = range_start
                    clip_end = range_end

                perk_ytd_redeemed = 0.0
                cycle_used_total = 0.0
                cycle_allowance_total = 0.0
                cycle_periods_out = []
                matched_by_id: dict[str, PerkMatchedTransactionOut] = {}
                used_sources: set[str] = set()
                evaluated_windows: list[
                    tuple[
                        PeriodWindow,
                        bool,
                        bool,
                        float,
                        float,
                        str,
                        float | None,
                        bool,
                        str,
                    ]
                ] = []

                for win, short_lbl, is_future in full_cycle:
                    cycle_allowance_total += win.allowance
                    is_cur = (not is_future) and (win.start_date <= today <= win.end_date)

                    if is_future:
                        evaluated_windows.append(
                            (win, True, False, 0.0, 0.0, "none", None, False, "")
                        )
                        cycle_periods_out.append(
                            PerkCyclePeriodOut(
                                period_key=win.period_key,
                                short_label=short_lbl,
                                period_label=win.period_label,
                                allowance=win.allowance,
                                used_amount=0.0,
                                status="future",
                                is_current=False,
                                is_future=True,
                            )
                        )
                        continue

                    if tracking_mode == "hybrid" and acc_id and keywords:
                        w_auto, w_matched = _match_transactions_for_window(
                            card_txs,
                            win,
                            keywords,
                            match_sign,
                            clip_start=clip_start,
                            clip_end=clip_end,
                        )
                    else:
                        w_auto, w_matched = 0.0, []

                    raw_ov = overrides_by_key.get((perk_id, win.period_key))
                    w_ov = _override_applies_to_scope(
                        cadence, raw_ov, period_mode, range_start, range_end, today
                    )
                    win_used, w_source, w_manual, w_marked, w_note = _resolve_window_usage(
                        win, w_auto, w_ov
                    )
                    if win_used > 0:
                        used_sources.add(w_source)
                    if w_source == "auto":
                        for m in w_matched:
                            matched_by_id[m.id] = m

                    ytd_win_used = win_used
                    if period_mode == "year" and cadence == "multi_year" and w_source == "auto":
                        target_year_prefix = f"{range_start.year:04d}-"
                        ytd_only = sum(
                            m.credited_value for m in w_matched if m.date.startswith(target_year_prefix)
                        )
                        ytd_win_used = round(min(win.allowance, ytd_only), 2)

                    if win.allowance > 0 and (win.allowance - win_used) <= 0.01:
                        seg_status = "used"
                    elif win_used > 0.0:
                        seg_status = "partial"
                    elif is_cur:
                        seg_status = "available"
                    else:
                        seg_status = "missed"

                    perk_ytd_redeemed += ytd_win_used
                    cycle_used_total += win_used
                    evaluated_windows.append(
                        (win, False, is_cur, win_used, w_auto, w_source, w_manual, w_marked, w_note)
                    )
                    cycle_periods_out.append(
                        PerkCyclePeriodOut(
                            period_key=win.period_key,
                            short_label=short_lbl,
                            period_label=win.period_label,
                            allowance=win.allowance,
                            used_amount=round(win_used, 2),
                            status=seg_status,  # type: ignore[arg-type]
                            is_current=is_cur,
                            is_future=False,
                        )
                    )

                perk_ytd_redeemed = round(perk_ytd_redeemed, 2)
                cycle_used_total = round(cycle_used_total, 2)
                cycle_allowance_total = round(cycle_allowance_total, 2)
                cycle_pct = (
                    round(min(100.0, (cycle_used_total / cycle_allowance_total) * 100.0), 1)
                    if cycle_allowance_total > 0
                    else 0.0
                )

                matched_txs = sorted(
                    matched_by_id.values(), key=lambda m: (m.date, m.id), reverse=True
                )

                # Pick focus window: live current window if in range, else last non-future window, else first.
                focus_entry = next((e for e in evaluated_windows if e[2]), None)
                if focus_entry is None:
                    non_future = [e for e in evaluated_windows if not e[1]]
                    focus_entry = non_future[-1] if non_future else evaluated_windows[0]

                (
                    current_win,
                    focus_is_future,
                    focus_is_cur,
                    focus_used,
                    focus_auto,
                    focus_source,
                    focus_manual,
                    focus_marked,
                    focus_note,
                ) = focus_entry

                used_amt = focus_used
                manual_val = focus_manual
                is_marked = focus_marked
                manual_note = focus_note

                if len(evaluated_windows) == 1:
                    auto_amt = focus_auto
                    source = focus_source
                    remaining_amt = round(max(0.0, current_win.allowance - focus_used), 2)
                    usage_pct = (
                        round(min(100.0, (focus_used / current_win.allowance) * 100.0), 1)
                        if current_win.allowance > 0
                        else 0.0
                    )
                    if (not focus_is_future) and current_win.allowance > 0 and remaining_amt <= 0.01:
                        status = "used"
                    elif focus_used > 0.0:
                        status = "partial"
                    else:
                        status = "available"
                else:
                    auto_amt = round(sum(m.credited_value for m in matched_txs), 2)
                    if cycle_used_total <= 0.0:
                        source = "none"
                    elif "manual" in used_sources and "auto" not in used_sources:
                        source = "manual"
                    elif "auto" in used_sources:
                        source = "auto"
                    else:
                        source = "manual"
                    remaining_amt = (
                        round(max(0.0, current_win.allowance - focus_used), 2)
                        if (not is_historical and focus_is_cur)
                        else round(max(0.0, cycle_allowance_total - cycle_used_total), 2)
                    )
                    usage_pct = cycle_pct
                    if cycle_allowance_total > 0 and (cycle_allowance_total - cycle_used_total) <= 0.01:
                        status = "used"
                    elif cycle_used_total > 0.0:
                        status = "partial"
                    else:
                        status = "available"

                if not is_historical and focus_is_cur:
                    days_rem = max(0, (current_win.end_date - today).days)
                    focus_rem = round(max(0.0, current_win.allowance - focus_used), 2)
                    expiring = _is_expiring_soon(cadence, days_rem, focus_rem, is_active)
                    avail_for_card = focus_rem
                else:
                    days_rem = 0
                    expiring = False
                    avail_for_card = 0.0

                if period_mode == "year":
                    cycle_type, cycle_label = _resolve_cycle_metadata(
                        cadence=cadence,
                        today=date(range_start.year, 12, 31),
                        current_win=current_win,
                        multi_year_interval=interval,
                    )
                    perk_period_pot = perk_annual_pot
                else:
                    if cadence == "annual_anniversary":
                        cycle_type = "anniversary"
                        cycle_label = (
                            f"Billable Yr ({current_win.period_label})"
                            if len(evaluated_windows) == 1
                            else _format_range_label(range_start, range_end)
                        )
                    elif cadence == "multi_year":
                        cycle_type = "multi_year"
                        cycle_label = _format_range_label(range_start, range_end)
                    else:
                        cycle_type = "calendar"
                        cycle_label = _format_range_label(range_start, range_end)
                    perk_period_pot = cycle_allowance_total

            perk_out = CardPerkOut(
                id=perk_id,
                profile_id=prof_id,
                card_name=str(prof["card_name"]),
                account_id=acc_id,
                name=str(pr["name"]),
                description=str(pr["description"] or ""),
                amount=amount,
                december_bonus_amount=dec_bonus,
                cadence=cadence,  # type: ignore[arg-type]
                cadence_label=_cadence_label(cadence, interval),
                multi_year_interval=interval,
                tracking_mode=tracking_mode,  # type: ignore[arg-type]
                match_keywords=keywords,
                match_sign=match_sign,  # type: ignore[arg-type]
                is_active=is_active,
                sort_order=int(pr["sort_order"]),
                period_key=current_win.period_key,
                period_label=current_win.period_label,
                period_start=current_win.start_date.isoformat(),
                period_end=current_win.end_date.isoformat(),
                days_remaining=days_rem,
                allowance=current_win.allowance,
                auto_matched_amount=auto_amt,
                manual_amount=manual_val,
                is_marked_used=is_marked,
                manual_note=manual_note,
                used_amount=used_amt,
                remaining_amount=remaining_amt,
                usage_percent=usage_pct,
                usage_source=source,  # type: ignore[arg-type]
                status=status,  # type: ignore[arg-type]
                is_expiring_soon=expiring,
                matched_transactions=matched_txs,
                ytd_redeemed=perk_ytd_redeemed,
                annual_potential=perk_annual_pot,
                cycle_type=cycle_type,
                cycle_label=cycle_label,
                cycle_used=cycle_used_total,
                cycle_total=cycle_allowance_total,
                cycle_percent=cycle_pct,
                cycle_periods=cycle_periods_out,
            )
            card_perks_out.append(perk_out)

            if is_active:
                card_active_count += 1
                if status == "used":
                    card_used_count += 1
                if expiring:
                    card_expiring_count += 1
                    expiring_perks_all.append(perk_out)
                card_ytd_redeemed += perk_ytd_redeemed
                card_annual_potential += perk_annual_pot
                card_period_potential += perk_period_pot
                card_available_now += avail_for_card

        card_ytd_redeemed = round(card_ytd_redeemed, 2)
        card_annual_potential = round(card_annual_potential, 2)
        card_period_potential = round(card_period_potential, 2)
        card_available_now = round(card_available_now, 2)
        card_net = round(card_ytd_redeemed - card_fee, 2)
        fee_offset = round((card_ytd_redeemed / card_fee) * 100.0, 1) if card_fee > 0 else None

        cards_out.append(
            CardPerkProfileOut(
                id=prof_id,
                account_id=acc_id,
                account_name=prof["account_name"],
                account_mask=prof["account_mask"],
                institution_name=prof["institution_name"],
                template_id=str(prof["template_id"] or "custom"),
                card_name=str(prof["card_name"]),
                issuer=str(prof["issuer"] or ""),
                annual_fee=card_fee,
                renewal_month=ren_month,
                renewal_day=ren_day,
                card_color=str(prof["card_color"] or "#1C1C1E"),
                cycle_summary=_build_card_cycle_summary(card_perks_out),
                active_perk_count=card_active_count,
                used_perk_count=card_used_count,
                expiring_soon_count=card_expiring_count,
                current_cycle_available=card_available_now,
                ytd_redeemed=card_ytd_redeemed,
                annual_potential=card_annual_potential,
                period_potential=card_period_potential,
                net_value=card_net,
                fee_offset_percent=fee_offset,
                perks=card_perks_out,
            )
        )

        total_annual_fees += card_fee
        total_ytd_redeemed += card_ytd_redeemed
        total_annual_potential += card_annual_potential
        total_period_potential += card_period_potential
        total_available_now += card_available_now

    expiring_perks_all.sort(key=lambda p: (p.days_remaining, -p.remaining_amount, p.name))

    total_annual_fees = round(total_annual_fees, 2)
    total_ytd_redeemed = round(total_ytd_redeemed, 2)
    total_annual_potential = round(total_annual_potential, 2)
    total_period_potential = round(total_period_potential, 2)
    total_available_now = round(total_available_now, 2)
    total_net_value = round(total_ytd_redeemed - total_annual_fees, 2)
    overall_offset = (
        round((total_ytd_redeemed / total_annual_fees) * 100.0, 1)
        if total_annual_fees > 0
        else None
    )
    expiring_value = round(sum(p.remaining_amount for p in expiring_perks_all), 2)

    return PerksDashboardResponse(
        as_of_date=today.isoformat(),
        period_mode=period_mode,
        start_date=range_start.isoformat(),
        end_date=range_end.isoformat(),
        is_historical=is_historical,
        available_years=available_years,
        total_annual_fees=total_annual_fees,
        total_ytd_redeemed=total_ytd_redeemed,
        total_annual_potential=total_annual_potential,
        total_period_potential=total_period_potential,
        total_net_value=total_net_value,
        overall_fee_offset_percent=overall_offset,
        total_available_now=total_available_now,
        expiring_soon_count=len(expiring_perks_all),
        expiring_soon_value=expiring_value,
        expiring_perks=expiring_perks_all,
        cards=cards_out,
    )


# ---------- CRUD Operations ----------

def _validate_account_for_user(
    conn: sqlite3.Connection, user_id: str, account_id: str | None
) -> str | None:
    if not account_id:
        return None
    row = conn.execute(
        "SELECT id FROM accounts WHERE id = ? AND user_id = ?",
        (account_id, user_id),
    ).fetchone()
    if not row:
        raise ValueError("Selected account does not exist.")
    return str(row["id"])


def create_card_profile(
    conn: sqlite3.Connection,
    user_id: str,
    payload: CreateCardPerkProfileRequest,
) -> str:
    tpl = CARD_TEMPLATES_BY_ID.get(payload.template_id)
    if not tpl:
        raise ValueError(f"Unknown card template '{payload.template_id}'.")

    acc_id = _validate_account_for_user(conn, user_id, payload.account_id)
    now_iso = _utc_now_iso()
    prof_id = f"cprof_{uuid.uuid4().hex[:10]}"

    card_name = (payload.card_name or tpl["card_name"]).strip()
    issuer = (payload.issuer if payload.issuer is not None else tpl["issuer"]).strip()
    annual_fee = (
        round(float(payload.annual_fee), 2)
        if payload.annual_fee is not None
        else round(float(tpl["annual_fee"]), 2)
    )
    card_color = (payload.card_color or tpl["card_color"]).strip() or "#1C1C1E"

    conn.execute(
        """
        INSERT INTO card_perk_profiles (
            id, user_id, account_id, template_id, card_name, issuer,
            annual_fee, renewal_month, renewal_day, card_color, created_at, updated_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            prof_id,
            user_id,
            acc_id,
            tpl["template_id"],
            card_name,
            issuer,
            annual_fee,
            payload.renewal_month,
            payload.renewal_day,
            card_color,
            now_iso,
            now_iso,
        ),
    )

    for idx, p in enumerate(tpl["perks"], start=1):
        perk_id = f"perk_{uuid.uuid4().hex[:10]}"
        is_active_flag = 1 if p.get("is_active", True) else 0
        conn.execute(
            """
            INSERT INTO card_perks (
                id, user_id, profile_id, name, description, amount,
                december_bonus_amount, cadence, multi_year_interval,
                tracking_mode, match_keywords, match_sign,
                is_active, sort_order, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                perk_id,
                user_id,
                prof_id,
                p["name"],
                p.get("description", ""),
                round(float(p["amount"]), 2),
                round(float(p.get("december_bonus_amount", 0.0)), 2),
                p["cadence"],
                int(p.get("multi_year_interval", 4)),
                p.get("tracking_mode", "hybrid"),
                json.dumps([k.strip().lower() for k in p.get("match_keywords", []) if k.strip()]),
                p.get("match_sign", "credit"),
                is_active_flag,
                idx * 10,
                now_iso,
                now_iso,
            ),
        )

    return prof_id


def update_card_profile(
    conn: sqlite3.Connection,
    user_id: str,
    profile_id: str,
    payload: UpdateCardPerkProfileRequest,
) -> None:
    existing = conn.execute(
        "SELECT id FROM card_perk_profiles WHERE id = ? AND user_id = ?",
        (profile_id, user_id),
    ).fetchone()
    if not existing:
        raise KeyError("Card profile not found.")

    updates: list[str] = []
    params: list[object] = []

    if payload.card_name is not None:
        updates.append("card_name = ?")
        params.append(payload.card_name.strip())
    if payload.issuer is not None:
        updates.append("issuer = ?")
        params.append(payload.issuer.strip())
    if payload.clear_account:
        updates.append("account_id = NULL")
    elif payload.account_id is not None:
        acc_id = _validate_account_for_user(conn, user_id, payload.account_id or None)
        updates.append("account_id = ?")
        params.append(acc_id)
    if payload.annual_fee is not None:
        updates.append("annual_fee = ?")
        params.append(round(float(payload.annual_fee), 2))
    if payload.renewal_month is not None:
        updates.append("renewal_month = ?")
        params.append(payload.renewal_month)
    if payload.renewal_day is not None:
        updates.append("renewal_day = ?")
        params.append(payload.renewal_day)
    if payload.card_color is not None:
        updates.append("card_color = ?")
        params.append(payload.card_color.strip() or "#1C1C1E")

    if updates:
        updates.append("updated_at = ?")
        params.append(_utc_now_iso())
        conn.execute(
            f"UPDATE card_perk_profiles SET {', '.join(updates)} WHERE id = ? AND user_id = ?",
            [*params, profile_id, user_id],
        )


def delete_card_profile(conn: sqlite3.Connection, user_id: str, profile_id: str) -> None:
    cur = conn.execute(
        "DELETE FROM card_perk_profiles WHERE id = ? AND user_id = ?",
        (profile_id, user_id),
    )
    if cur.rowcount == 0:
        raise KeyError("Card profile not found.")


def create_card_perk(
    conn: sqlite3.Connection,
    user_id: str,
    profile_id: str,
    payload: CreateCardPerkRequest,
) -> str:
    prof = conn.execute(
        "SELECT id FROM card_perk_profiles WHERE id = ? AND user_id = ?",
        (profile_id, user_id),
    ).fetchone()
    if not prof:
        raise KeyError("Card profile not found.")

    max_order = conn.execute(
        "SELECT COALESCE(MAX(sort_order), 0) AS mx FROM card_perks WHERE profile_id = ? AND user_id = ?",
        (profile_id, user_id),
    ).fetchone()["mx"]

    now_iso = _utc_now_iso()
    perk_id = f"perk_{uuid.uuid4().hex[:10]}"
    cleaned_kws = [k.strip().lower() for k in payload.match_keywords if k.strip()]

    conn.execute(
        """
        INSERT INTO card_perks (
            id, user_id, profile_id, name, description, amount,
            december_bonus_amount, cadence, multi_year_interval,
            tracking_mode, match_keywords, match_sign,
            is_active, sort_order, created_at, updated_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?)
        """,
        (
            perk_id,
            user_id,
            profile_id,
            payload.name.strip(),
            payload.description.strip(),
            round(float(payload.amount), 2),
            round(float(payload.december_bonus_amount), 2),
            payload.cadence,
            payload.multi_year_interval,
            payload.tracking_mode,
            json.dumps(cleaned_kws),
            payload.match_sign,
            int(max_order) + 10,
            now_iso,
            now_iso,
        ),
    )
    return perk_id


def update_card_perk(
    conn: sqlite3.Connection,
    user_id: str,
    perk_id: str,
    payload: UpdateCardPerkRequest,
) -> None:
    existing = conn.execute(
        "SELECT id FROM card_perks WHERE id = ? AND user_id = ?",
        (perk_id, user_id),
    ).fetchone()
    if not existing:
        raise KeyError("Perk not found.")

    updates: list[str] = []
    params: list[object] = []

    if payload.name is not None:
        updates.append("name = ?")
        params.append(payload.name.strip())
    if payload.description is not None:
        updates.append("description = ?")
        params.append(payload.description.strip())
    if payload.amount is not None:
        updates.append("amount = ?")
        params.append(round(float(payload.amount), 2))
    if payload.december_bonus_amount is not None:
        updates.append("december_bonus_amount = ?")
        params.append(round(float(payload.december_bonus_amount), 2))
    if payload.cadence is not None:
        updates.append("cadence = ?")
        params.append(payload.cadence)
    if payload.multi_year_interval is not None:
        updates.append("multi_year_interval = ?")
        params.append(payload.multi_year_interval)
    if payload.tracking_mode is not None:
        updates.append("tracking_mode = ?")
        params.append(payload.tracking_mode)
    if payload.match_keywords is not None:
        cleaned_kws = [k.strip().lower() for k in payload.match_keywords if k.strip()]
        updates.append("match_keywords = ?")
        params.append(json.dumps(cleaned_kws))
    if payload.match_sign is not None:
        updates.append("match_sign = ?")
        params.append(payload.match_sign)
    if payload.is_active is not None:
        updates.append("is_active = ?")
        params.append(1 if payload.is_active else 0)

    if updates:
        updates.append("updated_at = ?")
        params.append(_utc_now_iso())
        conn.execute(
            f"UPDATE card_perks SET {', '.join(updates)} WHERE id = ? AND user_id = ?",
            [*params, perk_id, user_id],
        )


def delete_card_perk(conn: sqlite3.Connection, user_id: str, perk_id: str) -> None:
    cur = conn.execute(
        "DELETE FROM card_perks WHERE id = ? AND user_id = ?",
        (perk_id, user_id),
    )
    if cur.rowcount == 0:
        raise KeyError("Perk not found.")


def _resolve_allowance_for_period_key(
    cadence: str,
    period_key: str,
    amount: float,
    december_bonus_amount: float = 0.0,
) -> float:
    if cadence == "monthly" and re.fullmatch(r"\d{4}-12", period_key):
        return round(amount + december_bonus_amount, 2)
    return round(amount, 2)


def set_perk_usage(
    conn: sqlite3.Connection,
    user_id: str,
    perk_id: str,
    payload: SetPerkUsageRequest,
    as_of: date | None = None,
) -> None:
    row = conn.execute(
        """
        SELECT pr.*, p.renewal_month, p.renewal_day
        FROM card_perks pr
        JOIN card_perk_profiles p ON p.id = pr.profile_id
        WHERE pr.id = ? AND pr.user_id = ?
        """,
        (perk_id, user_id),
    ).fetchone()
    if not row:
        raise KeyError("Perk not found.")

    today = as_of or date.today()
    cadence = str(row["cadence"])
    base_amount = float(row["amount"])
    dec_bonus = float(row["december_bonus_amount"] or 0.0)
    current_win = resolve_current_period(
        cadence=cadence,
        today=today,
        amount=base_amount,
        december_bonus_amount=dec_bonus,
        renewal_month=int(row["renewal_month"]),
        renewal_day=int(row["renewal_day"]),
        multi_year_interval=int(row["multi_year_interval"] or 4),
    )
    period_key = (payload.period_key or current_win.period_key).strip()
    target_allowance = _resolve_allowance_for_period_key(
        cadence=cadence,
        period_key=period_key,
        amount=base_amount,
        december_bonus_amount=dec_bonus,
    )

    if payload.clear_override:
        conn.execute(
            "DELETE FROM perk_usage_overrides WHERE perk_id = ? AND period_key = ? AND user_id = ?",
            (perk_id, period_key, user_id),
        )
        return

    now_iso = _utc_now_iso()
    existing = conn.execute(
        "SELECT * FROM perk_usage_overrides WHERE perk_id = ? AND period_key = ? AND user_id = ?",
        (perk_id, period_key, user_id),
    ).fetchone()

    manual_amount = (
        round(float(payload.manual_amount), 2)
        if payload.manual_amount is not None
        else (
            None
            if payload.is_marked_used is True
            else (
                float(existing["manual_amount"])
                if existing and existing["manual_amount"] is not None
                else None
            )
        )
    )
    if payload.is_marked_used is not None:
        is_marked_used = 1 if payload.is_marked_used else 0
    elif manual_amount is not None:
        is_marked_used = 1 if manual_amount >= target_allowance - 0.01 else 0
    elif existing:
        is_marked_used = int(existing["is_marked_used"])
    else:
        is_marked_used = 1

    note = (
        payload.note.strip()
        if payload.note is not None
        else (str(existing["note"]) if existing else "")
    )

    if existing:
        conn.execute(
            """
            UPDATE perk_usage_overrides
            SET manual_amount = ?, is_marked_used = ?, note = ?, updated_at = ?
            WHERE id = ? AND user_id = ?
            """,
            (manual_amount, is_marked_used, note, now_iso, existing["id"], user_id),
        )
    else:
        conn.execute(
            """
            INSERT INTO perk_usage_overrides (
                id, user_id, perk_id, period_key, manual_amount,
                is_marked_used, note, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                f"pov_{uuid.uuid4().hex[:10]}",
                user_id,
                perk_id,
                period_key,
                manual_amount,
                is_marked_used,
                note,
                now_iso,
            ),
        )
